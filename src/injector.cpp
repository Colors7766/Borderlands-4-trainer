#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <tlhelp32.h>
#include <filesystem>
#include <string>
#include <vector>
#include <stdexcept>
#include "protocol.h"

namespace fs = std::filesystem;
static void Log(const std::string& text) { OutputDebugStringA((text + "\n").c_str()); }
static void Fail(const char* action) { throw std::runtime_error(std::string(action) + "，错误码：" + std::to_string(GetLastError())); }
struct Handle {
    HANDLE value = nullptr;
    explicit Handle(HANDLE v = nullptr) : value(v) {}
    ~Handle() { if (value && value != INVALID_HANDLE_VALUE) CloseHandle(value); }
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
};
static uintptr_t RemoteModule(DWORD pid, const std::wstring& name, const fs::path* exact = nullptr) {
    Handle snapshot(CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid));
    if (snapshot.value == INVALID_HANDLE_VALUE) return 0;
    MODULEENTRY32W entry{sizeof(entry)};
    for (BOOL more = Module32FirstW(snapshot.value, &entry); more; more = Module32NextW(snapshot.value, &entry)) {
        if (_wcsicmp(entry.szModule, name.c_str())) continue;
        if (exact && _wcsicmp(entry.szExePath, exact->c_str())) continue;
        return reinterpret_cast<uintptr_t>(entry.modBaseAddr);
    }
    return 0;
}
struct GameProcess {
    DWORD pid = 0;
    fs::path executable;
};
static GameProcess FindGame() {
    Handle snapshot(CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0));
    if (snapshot.value == INVALID_HANDLE_VALUE) Fail("无法读取游戏进程列表");
    PROCESSENTRY32W entry{sizeof(entry)};
    GameProcess found;
    for (BOOL more = Process32FirstW(snapshot.value, &entry); more; more = Process32NextW(snapshot.value, &entry)) {
        if (_wcsicmp(entry.szExeFile, L"Borderlands4.exe")) continue;
        Handle process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, entry.th32ProcessID));
        wchar_t path[32768]{}; DWORD size = static_cast<DWORD>(std::size(path));
        if (!process.value || !QueryFullProcessImageNameW(process.value, 0, path, &size)) continue;
        if (found.pid) throw std::runtime_error("检测到多个 Borderlands4.exe 进程，请只保留一个。");
        found.pid = entry.th32ProcessID;
        found.executable = fs::path(path);
    }
    if (!found.pid) throw std::runtime_error("请先启动《无主之地 4》，再运行注入器。");
    return found;
}
static DWORD ReadRemoteReady(HANDLE process, DWORD pid, const fs::path& dll, const char* name) {
    const auto base = RemoteModule(pid, dll.filename().wstring(), &dll);
    if (!base) throw std::runtime_error("读取模块尚未加载");
    HMODULE local = LoadLibraryExW(dll.c_str(), nullptr, DONT_RESOLVE_DLL_REFERENCES);
    if (!local) Fail("无法检查读取模块导出");
    const auto function = GetProcAddress(local, name);
    if (!function) { FreeLibrary(local); Fail("没有找到状态接口"); }
    const uintptr_t address = base + reinterpret_cast<uintptr_t>(function) - reinterpret_cast<uintptr_t>(local);
    FreeLibrary(local);
    Handle thread(CreateRemoteThread(process, nullptr, 0, reinterpret_cast<LPTHREAD_START_ROUTINE>(address), nullptr, 0, nullptr));
    if (!thread.value || WaitForSingleObject(thread.value, 5000) != WAIT_OBJECT_0) Fail("无法读取插件状态");
    DWORD result = 0; GetExitCodeThread(thread.value, &result);
    return result & 0xff;
}
static void LoadRemoteDll(HANDLE process, DWORD pid, const fs::path& dll) {
    if (!fs::is_regular_file(dll)) throw std::runtime_error("缺少 DLL 文件：" + dll.u8string());
    if (RemoteModule(pid, dll.filename().wstring(), &dll)) { Log("已加载：" + dll.filename().u8string()); return; }
    // Resolve the real owner of LoadLibraryW, including forwarded KernelBase exports.
    const auto load = GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "LoadLibraryW");
    HMODULE owner = nullptr;
    if (!load || !GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
        reinterpret_cast<LPCWSTR>(load), &owner)) Fail("无法定位系统加载接口");
    wchar_t ownerPath[32768]{};
    GetModuleFileNameW(owner, ownerPath, static_cast<DWORD>(std::size(ownerPath)));
    const auto remoteOwner = RemoteModule(pid, fs::path(ownerPath).filename().wstring());
    if (!remoteOwner) throw std::runtime_error("无法在游戏内定位系统加载模块。");
    const auto address = remoteOwner + reinterpret_cast<uintptr_t>(load) - reinterpret_cast<uintptr_t>(owner);
    const auto text = dll.wstring();
    const SIZE_T bytes = (text.size() + 1) * sizeof(wchar_t);
    void* remote = VirtualAllocEx(process, nullptr, bytes, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (!remote) Fail("无法分配 DLL 路径空间");
    SIZE_T written = 0;
    if (!WriteProcessMemory(process, remote, text.c_str(), bytes, &written) || written != bytes) {
        VirtualFreeEx(process, remote, 0, MEM_RELEASE); Fail("无法传递 DLL 路径");
    }
    Handle thread(CreateRemoteThread(process, nullptr, 0, reinterpret_cast<LPTHREAD_START_ROUTINE>(address), remote, 0, nullptr));
    if (!thread.value) { VirtualFreeEx(process, remote, 0, MEM_RELEASE); Fail("无法启动 DLL 加载"); }
    const auto wait = WaitForSingleObject(thread.value, 30000);
    if (wait != WAIT_OBJECT_0) throw std::runtime_error("DLL 加载仍未返回；已保留路径空间，请查看注入日志。");
    VirtualFreeEx(process, remote, 0, MEM_RELEASE);
    if (!RemoteModule(pid, dll.filename().wstring(), &dll)) throw std::runtime_error("游戏未载入 DLL：" + dll.filename().u8string());
    Log("已载入：" + dll.filename().u8string());
}
int wmain(int argc, wchar_t** argv) {
    const bool sdkOnly = argc > 1 && std::wstring(argv[1]) == L"--sdk-only";
    try {
        if (argc > 2 && std::wstring(argv[1]) == L"--verify-ipc") {
            const DWORD pid = std::stoul(argv[2]);
            const auto name = L"Local\\BL4BorderlandsESP_" + std::to_wstring(pid);
            Handle map(OpenFileMappingW(FILE_MAP_READ, FALSE, name.c_str()));
            if (!map.value) throw std::runtime_error("读取插件未创建数据通道。");
            void* view = MapViewOfFile(map.value, FILE_MAP_READ, 0, 0, esp::MappingSize);
            if (!view) Fail("无法打开数据通道");
            esp::Snapshot frame;
            const bool valid = esp::ReadSnapshot(view, pid, frame);
            UnmapViewOfFile(view);
            if (!valid) throw std::runtime_error("数据帧过期或版本不匹配。");
            size_t boxes = 0;
            for (const auto& item : frame.segments) if (item.flags & esp::BoxFlag) ++boxes;
            Log("PASS: pid=" + std::to_string(pid) + " status=" + std::to_string(frame.header.status) +
                " actors=" + std::to_string(frame.header.actorCount) + " segments=" + std::to_string(frame.segments.size()) +
                " width=" + std::to_string(frame.header.width) + " height=" + std::to_string(frame.header.height) +
                " boxes=" + std::to_string(boxes) + " message=" + frame.header.message);
            return 0;
        }
        wchar_t self[32768]{}; GetModuleFileNameW(nullptr, self, static_cast<DWORD>(std::size(self)));
        const auto root = fs::path(self).parent_path();
        const auto game = FindGame();
        const auto target = game.executable;
        const DWORD pid = game.pid;
        Log("目标游戏进程：" + std::to_string(pid));
        Handle process(OpenProcess(SYNCHRONIZE | PROCESS_CREATE_THREAD | PROCESS_QUERY_INFORMATION | PROCESS_VM_OPERATION | PROCESS_VM_WRITE | PROCESS_VM_READ, FALSE, pid));
        if (!process.value) Fail("无法打开游戏进程");
        USHORT targetMachine = 0, nativeMachine = 0;
        if (!IsWow64Process2(process.value, &targetMachine, &nativeMachine) || targetMachine != IMAGE_FILE_MACHINE_UNKNOWN || nativeMachine != IMAGE_FILE_MACHINE_AMD64)
            throw std::runtime_error("需要 64 位游戏进程。");
        const auto plugins = target.parent_path() / "Plugins";
        if (argc > 1 && std::wstring(argv[1]) == L"--sdk-state") {
            const auto initialized = ReadRemoteReady(process.value, pid, plugins / "unrealsdk.dll", "_unrealsdk_export__is_initialized");
            const auto console = ReadRemoteReady(process.value, pid, plugins / "unrealsdk.dll", "_unrealsdk_export__is_console_ready");
            const auto python = ReadRemoteReady(process.value, pid, plugins / "python314.dll", "Py_IsInitialized");
            Log("SDK_STATE initialized=" + std::to_string(initialized) + " console=" + std::to_string(console) + " python=" + std::to_string(python));
            return 0;
        }
        // The dependency DLLs initialize inside the selected game process.
        for (const auto* name : {L"python314.dll", L"python3.dll", L"unrealsdk.dll", L"pyunrealsdk.dll"})
            LoadRemoteDll(process.value, pid, plugins / name);
        if (sdkOnly) return 0;
        LoadRemoteDll(process.value, pid, root / "BorderlandsESP_D3D11.dll");
        const auto eventName = L"Local\\BL4BorderlandsESP_InjectedReady_" + std::to_wstring(pid);
        for (int attempt = 0; attempt < 100; ++attempt) {
            Handle event(OpenEventW(SYNCHRONIZE, FALSE, eventName.c_str()));
            if (event.value && WaitForSingleObject(event.value, 0) == WAIT_OBJECT_0) {
                Log("注入式 ImGui 已在游戏画面内完成绘制。"); return 0;
            }
            if (WaitForSingleObject(process.value, 100) == WAIT_OBJECT_0) throw std::runtime_error("游戏进程已退出。");
        }
        Log("DLL 已载入，等待游戏画面。");
        return 2;
    } catch (const std::exception& error) {
        Log(std::string("错误：") + error.what());
        if (argc == 1) {
            const auto text = std::string(error.what());
            const int size = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
            std::wstring wide(size, L'\0'); MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, wide.data(), size);
            MessageBoxW(nullptr, wide.c_str(), L"透视注入器", MB_OK | MB_ICONERROR);
        }
        return 1;
    }
}
