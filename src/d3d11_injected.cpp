#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_3.h>
#include <dcomp.h>
#include <wrl/client.h>
#include <filesystem>
#include <string>
#include <sstream>
#include <stdexcept>
#include <algorithm>
#include <iostream>
#include <atomic>
#include <chrono>
#include "imgui.h"
#include "imgui_internal.h"
#include "imgui_impl_win32.h"
#include "imgui_impl_dx11.h"
#include "bridge_reload_embedded.h"
#include "menu.h"
#include "drop_rate_hook.h"
#include "drop_quality_hook.h"
#include "snapshot_smoothing.h"
#include "native_pose.h"

using Microsoft::WRL::ComPtr;
namespace fs = std::filesystem;
static HMODULE thisModule = nullptr;
static fs::path root;
static std::atomic<bool> menuOpen{false}, shouldQuit{false};
static HWND gameWindow = nullptr;
static HWND inputWindow = nullptr;
static HANDLE readyEvent = nullptr;
struct FramePacer {
    HANDLE timer = nullptr;
    std::chrono::steady_clock::time_point deadline{};
    ~FramePacer() { if (timer) CloseHandle(timer); }
    void Init() {
        timer = CreateWaitableTimerExW(nullptr, nullptr, 0x00000002, TIMER_ALL_ACCESS);
        if (!timer) timer = CreateWaitableTimerExW(nullptr, nullptr, 0, TIMER_ALL_ACCESS);
        if (!timer) throw std::runtime_error("Frame timer creation failed");
        deadline = std::chrono::steady_clock::now();
    }
    void Wait() {
        const auto interval = std::chrono::nanoseconds(1000000000 / 144);
        const auto now = std::chrono::steady_clock::now();
        if (now > deadline + interval) deadline = now;
        if (deadline > now) {
            LARGE_INTEGER due{};
            due.QuadPart = -std::max<long long>(1,
                std::chrono::duration_cast<std::chrono::nanoseconds>(deadline - now).count() / 100);
            if (!SetWaitableTimer(timer, &due, 0, nullptr, nullptr, FALSE) ||
                WaitForSingleObject(timer, 1000) != WAIT_OBJECT_0)
                throw std::runtime_error("Frame timer wait failed");
        }
        deadline += interval;
    }
};
extern IMGUI_IMPL_API LRESULT ImGui_ImplWin32_WndProcHandler(HWND, UINT, WPARAM, LPARAM);

static void Log(const std::string& text) {
    OutputDebugStringA((text + "\n").c_str());
}
static void Check(HRESULT result, const char* operation) {
    if (FAILED(result)) {
        std::ostringstream text;
        text << operation << " HRESULT=0x" << std::hex << static_cast<unsigned long>(result);
        throw std::runtime_error(text.str());
    }
}

static std::string PythonStringLiteral(const std::string& value) {
    std::string escaped = "'";
    for (unsigned char ch : value) {
        switch (ch) {
        case '\\': escaped += "\\\\"; break;
        case '\'': escaped += "\\'"; break;
        case '\n': escaped += "\\n"; break;
        case '\r': escaped += "\\r"; break;
        case '\t': escaped += "\\t"; break;
        default: escaped.push_back(static_cast<char>(ch)); break;
        }
    }
    escaped += "'";
    return escaped;
}

static void QueueBridgeReload() {
    HMODULE python = GetModuleHandleW(L"python314.dll");
    if (!python) { Log("Bridge reload skipped: SDK Python is not loaded"); return; }
    auto initialized = reinterpret_cast<int(*)()>(GetProcAddress(python, "Py_IsInitialized"));
    auto ensure = reinterpret_cast<int(*)()>(GetProcAddress(python, "PyGILState_Ensure"));
    auto release = reinterpret_cast<void(*)(int)>(GetProcAddress(python, "PyGILState_Release"));
    auto run = reinterpret_cast<int(*)(const char*, void*)>(GetProcAddress(python, "PyRun_SimpleStringFlags"));
    if (!initialized || !ensure || !release || !run || !initialized()) {
        Log("Bridge reload skipped: Python API unavailable"); return;
    }
    const auto filename = (root / "bridge/reload.py").generic_u8string();
    const auto fileLiteral = PythonStringLiteral(filename);
    std::string bridgeSourcesJson;
    for (const char* part : BridgeSourcesJsonParts) bridgeSourcesJson += part;
    const std::string script = "import json as __bl4_json\n__bl4_globals = {'__name__': '__bl4_esp_reload__', '__file__': " +
        fileLiteral + ", 'BRIDGE_SOURCES': __bl4_json.loads(" + PythonStringLiteral(bridgeSourcesJson) + ")}\n"
        "exec(compile(" + PythonStringLiteral(BridgeReloadSource) + ", " + fileLiteral +
        ", 'exec'), __bl4_globals, __bl4_globals)\n";
    const int state = ensure();
    const int result = run(script.c_str(), nullptr);
    release(state);
    Log(result == 0 ? "Bridge reload queued on game thread" : "Bridge reload scheduling failed; see SDK log");
}
static LRESULT CALLBACK WindowProc(HWND hwnd, UINT message, WPARAM wp, LPARAM lp) {
    if (message == WM_CLOSE) { shouldQuit = true; return 0; }
    if (message == WM_DESTROY) { PostQuitMessage(0); return 0; }
    if (message == WM_NCHITTEST) return HTTRANSPARENT;
    if (message == WM_MOUSEACTIVATE) return MA_NOACTIVATE;
    return DefWindowProcW(hwnd, message, wp, lp);
}

static void ReleaseMenuCapture() {
    if (ImGui::GetCurrentContext() && ImGui::GetIO().BackendPlatformUserData) {
        for (UINT message : {WM_LBUTTONUP, WM_RBUTTONUP, WM_MBUTTONUP})
            ImGui_ImplWin32_WndProcHandler(inputWindow, message, 0, 0);
        ImGui_ImplWin32_WndProcHandler(inputWindow, WM_XBUTTONUP, MAKEWPARAM(0, XBUTTON1), 0);
        ImGui_ImplWin32_WndProcHandler(inputWindow, WM_XBUTTONUP, MAKEWPARAM(0, XBUTTON2), 0);
        ImGui::GetIO().ClearInputMouse();
    }
    if (GetCapture() == inputWindow) ReleaseCapture();
}

static LRESULT CALLBACK InputWindowProc(HWND hwnd, UINT message, WPARAM wp, LPARAM lp) {
    if (message == WM_MOUSEACTIVATE) return MA_NOACTIVATE;
    if (message == WM_CLOSE) { shouldQuit = true; return 0; }
    if (message == WM_NCHITTEST) return menuOpen.load() ? HTCLIENT : HTTRANSPARENT;
    if (menuOpen.load() && ImGui::GetCurrentContext())
        ImGui_ImplWin32_WndProcHandler(hwnd, message, wp, lp);
    return DefWindowProcW(hwnd, message, wp, lp);
}

static void ForwardInventoryKeyboard() {
    static std::array<bool, 256> wasDown{};
    if (!menuOpen.load() || !InventoryTextInputActive()) {
        if (ImGui::GetCurrentContext())
            for (int key = 0; key < 256; ++key) if (wasDown[key]) {
                ImGui_ImplWin32_WndProcHandler(inputWindow, WM_KEYUP, key, 0);
                wasDown[key] = false;
            }
        return;
    }
    BYTE keyboard[256]{};
    GetKeyboardState(keyboard);
    const HKL layout = GetKeyboardLayout(0);
    for (int key = 8; key < 256; ++key) {
        if (key == VK_LBUTTON || key == VK_RBUTTON || key == VK_MBUTTON ||
            key == VK_XBUTTON1 || key == VK_XBUTTON2) continue;
        const bool down = (GetAsyncKeyState(key) & 0x8000) != 0;
        if (down && !wasDown[key]) {
            const LPARAM keyData = static_cast<LPARAM>(MapVirtualKeyW(key, MAPVK_VK_TO_VSC) << 16);
            ImGui_ImplWin32_WndProcHandler(inputWindow, WM_KEYDOWN, key, keyData);
            WCHAR characters[4]{};
            const int count = ToUnicodeEx(key, static_cast<UINT>((keyData >> 16) & 0xff),
                keyboard, characters, 4, 0, layout);
            for (int index = 0; index < count; ++index)
                ImGui_ImplWin32_WndProcHandler(inputWindow, WM_CHAR, characters[index], 1);
        } else if (!down && wasDown[key]) {
            ImGui_ImplWin32_WndProcHandler(inputWindow, WM_KEYUP, key, 0);
        }
        wasDown[key] = down;
    }
}

static void UpdateMenuRegion() {
    if (!menuOpen.load()) return;
    HRGN region = CreateRectRgn(0, 0, 0, 0);
    if (!region) throw std::runtime_error("Menu region allocation failed");
    auto& context = *ImGui::GetCurrentContext();
    for (const ImGuiWindow* window : context.Windows) {
        if (!window->Active || window->Hidden || (window->Flags & ImGuiWindowFlags_NoMouseInputs)) continue;
        HRGN part = CreateRectRgn(static_cast<int>(std::floor(window->Pos.x)),
            static_cast<int>(std::floor(window->Pos.y)),
            static_cast<int>(std::ceil(window->Pos.x + window->Size.x)),
            static_cast<int>(std::ceil(window->Pos.y + window->Size.y)));
        if (!part) { DeleteObject(region); throw std::runtime_error("Menu subregion allocation failed"); }
        CombineRgn(region, region, part, RGN_OR);
        DeleteObject(part);
    }
    HRGN previous = CreateRectRgn(0, 0, 0, 0);
    const bool same = previous && GetWindowRgn(inputWindow, previous) != ERROR && EqualRgn(previous, region);
    if (previous) DeleteObject(previous);
    if (same) DeleteObject(region);
    else if (!SetWindowRgn(inputWindow, region, FALSE)) {
        DeleteObject(region);
        throw std::runtime_error("Menu input region update failed");
    }
}

struct GameWindow {
    HWND hwnd = nullptr;
    DWORD pid = 0;
};
static BOOL CALLBACK FindGameWindow(HWND hwnd, LPARAM parameter) {
    auto& result = *reinterpret_cast<GameWindow*>(parameter);
    if (!IsWindowVisible(hwnd) || GetWindow(hwnd, GW_OWNER)) return TRUE;
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid != GetCurrentProcessId()) return TRUE;
    wchar_t className[256]{};
    GetClassNameW(hwnd, className, static_cast<int>(std::size(className)));
    if (wcscmp(className, L"BL4BorderlandsESP_D3D11") == 0 ||
        wcscmp(className, L"BL4BorderlandsESP_MenuInput") == 0) return TRUE;
    RECT rect{};
    if (!GetClientRect(hwnd, &rect) || rect.right < 320 || rect.bottom < 200) return TRUE;
    result.hwnd = hwnd;
    result.pid = pid;
    return FALSE;
}

struct D3D11Overlay {
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<IDXGISwapChain1> swap;
    ComPtr<ID3D11RenderTargetView> target;
    ComPtr<IDCompositionDevice> composition;
    ComPtr<IDCompositionTarget> compositionTarget;
    ComPtr<IDCompositionVisual> visual;
    UINT width = 0, height = 0;
    HANDLE frameReady = nullptr;

    void Init(HWND hwnd, UINT w, UINT h) {
        const D3D_FEATURE_LEVEL levels[] = {D3D_FEATURE_LEVEL_11_0, D3D_FEATURE_LEVEL_10_0};
        Check(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr,
            D3D11_CREATE_DEVICE_BGRA_SUPPORT, levels, 2, D3D11_SDK_VERSION,
            &device, nullptr, &context), "D3D11CreateDevice");
        ComPtr<IDXGIDevice> dxgiDevice;
        Check(device.As(&dxgiDevice), "IDXGIDevice");
        ComPtr<IDXGIAdapter> adapter;
        Check(dxgiDevice->GetAdapter(&adapter), "GetAdapter");
        ComPtr<IDXGIFactory2> factory;
        Check(adapter->GetParent(IID_PPV_ARGS(&factory)), "IDXGIFactory2");
        DXGI_SWAP_CHAIN_DESC1 desc{};
        desc.Width = w; desc.Height = h; desc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
        desc.SampleDesc.Count = 1; desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
        desc.BufferCount = 2; desc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_SEQUENTIAL;
        desc.AlphaMode = DXGI_ALPHA_MODE_PREMULTIPLIED;
        desc.Flags = DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT;
        Check(factory->CreateSwapChainForComposition(device.Get(), &desc, nullptr, &swap), "CreateSwapChainForComposition");
        ComPtr<IDXGISwapChain2> pacedSwap;
        Check(swap.As(&pacedSwap), "IDXGISwapChain2");
        Check(pacedSwap->SetMaximumFrameLatency(1), "SetMaximumFrameLatency");
        frameReady = pacedSwap->GetFrameLatencyWaitableObject();
        if (!frameReady) throw std::runtime_error("Frame latency waitable object unavailable");
        Check(DCompositionCreateDevice(dxgiDevice.Get(), IID_PPV_ARGS(&composition)), "DCompositionCreateDevice");
        Check(composition->CreateTargetForHwnd(hwnd, TRUE, &compositionTarget), "CreateTargetForHwnd");
        Check(composition->CreateVisual(&visual), "CreateVisual");
        Check(visual->SetContent(swap.Get()), "SetContent");
        Check(compositionTarget->SetRoot(visual.Get()), "SetRoot");
        Check(composition->Commit(), "Commit");
        width = w; height = h;
        CreateTarget();
    }
    void CreateTarget() {
        ComPtr<ID3D11Texture2D> buffer;
        Check(swap->GetBuffer(0, IID_PPV_ARGS(&buffer)), "GetBuffer");
        Check(device->CreateRenderTargetView(buffer.Get(), nullptr, &target), "CreateRenderTargetView");
    }
    void Resize(UINT w, UINT h) {
        if (!w || !h || (w == width && h == height)) return;
        context->OMSetRenderTargets(0, nullptr, nullptr);
        target.Reset();
        Check(swap->ResizeBuffers(0, w, h, DXGI_FORMAT_UNKNOWN, DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT), "ResizeBuffers");
        width = w; height = h;
        CreateTarget();
    }
    void Present() {
        const float clear[4] = {};
        auto* rt = target.Get();
        context->OMSetRenderTargets(1, &rt, nullptr);
        context->ClearRenderTargetView(rt, clear);
        ImGui_ImplDX11_RenderDrawData(ImGui::GetDrawData());
        const HRESULT result = swap->Present(1, 0);
        if (result != DXGI_STATUS_OCCLUDED) Check(result, "Present");
    }
    void Shutdown() {
        if (frameReady) { CloseHandle(frameReady); frameReady = nullptr; }
        if (compositionTarget) {
            compositionTarget->SetRoot(nullptr);
            if (composition) composition->Commit();
        }
        target.Reset();
        visual.Reset();
        compositionTarget.Reset();
        composition.Reset();
        swap.Reset();
        context.Reset();
        device.Reset();
        width = height = 0;
    }
};

struct SharedMemory {
    HANDLE handle = nullptr;
    void* view = nullptr;
    ~SharedMemory() { Close(); }
    void Close() {
        if (view) UnmapViewOfFile(view);
        if (handle) CloseHandle(handle);
        view = nullptr; handle = nullptr;
    }
    bool Open(DWORD pid) {
        const auto name = L"Local\\BL4BorderlandsESP_" + std::to_wstring(pid);
        handle = OpenFileMappingW(FILE_MAP_READ | FILE_MAP_WRITE, FALSE, name.c_str());
        if (!handle) return false;
        view = MapViewOfFile(handle, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, esp::MappingSize);
        if (!view) { Close(); return false; }
        return true;
    }
};

static void SetInteractive(HWND hwnd, bool open) {
    (void)hwnd;
    if (!open) ReleaseMenuCapture();
    if (!open) CapturingAimKey() = false;
    if (!open) CapturingTeleportKey() = false;
    if (!open) CapturingAimTeleportKey() = false;
    if (!open) CapturingFlightKey() = false;
    menuOpen = open;
    if (!open) ShowWindow(inputWindow, SW_HIDE);
    // The drawing window is always layered + transparent. Only the bounded menu
    // input region accepts clicks, and neither window takes foreground focus.
}

static DWORD RunOverlay() {
    HWND hwnd = nullptr;
    bool win32Initialized = false, dx11Initialized = false;
    bool classRegistered = false;
    bool inputClassRegistered = false;
    D3D11Overlay graphics;
    SharedMemory shared;
    FramePacer pacer;
    esp::SnapshotSmoothing smoothing;
    native_pose::Reader nativeReader;
    DropRateHook dropRateHook;
    DropQualityHook dropQualityHook;
    bool dropRateAvailable = false;
    bool dropQualityAvailable = false;
    try {
        wchar_t path[32768]{};
        GetModuleFileNameW(thisModule, path, static_cast<DWORD>(std::size(path)));
        root = fs::path(path).parent_path();
        Log("D3D11 in-process overlay started; game render thread is not hooked; pid=" + std::to_string(GetCurrentProcessId()));
        const auto readyName = L"Local\\BL4BorderlandsESP_InjectedReady_" + std::to_wstring(GetCurrentProcessId());
        readyEvent = CreateEventW(nullptr, TRUE, FALSE, readyName.c_str());
        if (!readyEvent) throw std::runtime_error("D3D11 overlay readiness event failed");
        GameWindow game;
        for (int attempt = 0; attempt < 300 && !game.hwnd; ++attempt) {
            EnumWindows(FindGameWindow, reinterpret_cast<LPARAM>(&game));
            if (!game.hwnd) Sleep(100);
        }
        if (!game.hwnd) throw std::runtime_error("Timed out waiting for the game's window");
        gameWindow = game.hwnd;
        Log("Selected in-process target HWND=" + std::to_string(reinterpret_cast<uintptr_t>(game.hwnd)));
        RECT client{}; GetClientRect(game.hwnd, &client);
        POINT origin{}; ClientToScreen(game.hwnd, &origin);
        UINT w = static_cast<UINT>(client.right), h = static_cast<UINT>(client.bottom);
        if (!w || !h) throw std::runtime_error("Game window has no drawable area");
        const HINSTANCE instance = GetModuleHandleW(nullptr);
        WNDCLASSEXW wc{sizeof(wc)};
        wc.lpfnWndProc = WindowProc; wc.hInstance = instance;
        wc.hCursor = LoadCursorW(nullptr, IDC_ARROW); wc.lpszClassName = L"BL4BorderlandsESP_D3D11";
        if (!RegisterClassExW(&wc))
            throw std::runtime_error("RegisterClassExW failed");
        classRegistered = true;
        const DWORD exStyle = WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED |
            WS_EX_TRANSPARENT | WS_EX_NOREDIRECTIONBITMAP;
        hwnd = CreateWindowExW(exStyle, wc.lpszClassName, L"BorderlandsESP",
            WS_POPUP, origin.x, origin.y, static_cast<int>(w), static_cast<int>(h),
            nullptr, nullptr, instance, nullptr);
        if (!hwnd) throw std::runtime_error("CreateWindowExW failed");
        if (!SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA))
            throw std::runtime_error("Layered click-through initialization failed");
        wc.lpfnWndProc = InputWindowProc;
        wc.lpszClassName = L"BL4BorderlandsESP_MenuInput";
        if (!RegisterClassExW(&wc)) throw std::runtime_error("Menu input class registration failed");
        inputClassRegistered = true;
        inputWindow = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED,
            wc.lpszClassName, L"BL4 ESP Menu Input", WS_POPUP, origin.x, origin.y,
            static_cast<int>(w), static_cast<int>(h), nullptr, nullptr, instance, nullptr);
        if (!inputWindow || !SetLayeredWindowAttributes(inputWindow, 0, 1, LWA_ALPHA))
            throw std::runtime_error("Menu input window initialization failed");
        HRGN emptyRegion = CreateRectRgn(0, 0, 0, 0);
        if (!emptyRegion || !SetWindowRgn(inputWindow, emptyRegion, FALSE)) {
            if (emptyRegion) DeleteObject(emptyRegion);
            throw std::runtime_error("Empty menu input region failed");
        }
        Log("Created independent D3D11 overlay window");
        graphics.Init(hwnd, w, h);
        pacer.Init();
        Log("D3D11 DirectComposition surface initialized");
        IMGUI_CHECKVERSION(); ImGui::CreateContext();
        auto& io = ImGui::GetIO(); io.IniFilename = nullptr; io.LogFilename = nullptr;
        ImGui::StyleColorsDark(); LoadChineseFont();
        EspSettings settings; settings.Load(root / "settings.ini");
        dropRateAvailable = dropRateHook.Install();
        if (dropRateAvailable) {
            dropRateHook.SetEnabled(settings.maxDropRate);
            Log("Maximum drop-rate hook installed from verified signature");
        } else {
            Log("Maximum drop-rate hook unavailable: " + dropRateHook.Error());
        }
        dropQualityAvailable = dropQualityHook.Install();
        if (dropQualityAvailable) {
            dropQualityHook.SetEnabled(settings.maxDropQuality);
            Log("Maximum drop-quality hook installed from verified signature");
        } else {
            Log("Maximum drop-quality hook unavailable: " + dropQualityHook.Error());
        }
        win32Initialized = ImGui_ImplWin32_Init(inputWindow);
        if (!win32Initialized) throw std::runtime_error("ImGui Win32 backend initialization failed");
        dx11Initialized = ImGui_ImplDX11_Init(graphics.device.Get(), graphics.context.Get());
        if (!dx11Initialized) throw std::runtime_error("ImGui D3D11 backend initialization failed");
        RegisterHotKey(hwnd, 1, MOD_NOREPEAT, VK_INSERT);
        if (!RegisterHotKey(hwnd, 3, MOD_NOREPEAT, VK_END))
            throw std::runtime_error("End hotkey registration failed");
        QueueBridgeReload();
        ULONGLONG lastConnect = 0;
        uint64_t renderedFrames = 0, lastFrameLog = 0;
        bool connected = false;
        bool quit = false;
        bool teleportWasDown = false;
        bool aimTeleportWasDown = false;
        bool flightWasDown = false;
        ULONGLONG lastAimLog = 0;
        RECT lastPlacement{};
        while (!quit && !shouldQuit.load()) {
            MSG msg{};
            while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
                if (msg.message == WM_QUIT) quit = true;
                if (msg.message == WM_HOTKEY) {
                    const HWND foreground = GetForegroundWindow();
                    if (foreground == gameWindow || foreground == hwnd) {
                        if (msg.wParam == 1) SetInteractive(hwnd, !menuOpen.load());
                        if (msg.wParam == 3) {
                            quit = true;
                            break;
                        }
                    }
                }
                TranslateMessage(&msg); DispatchMessageW(&msg);
            }
            if (quit) break;
            if (!IsWindow(gameWindow)) break;
            if (IsIconic(gameWindow)) {
                esp::WriteAim(shared.view, false, 0);
                SetInteractive(hwnd, false);
                ShowWindow(hwnd, SW_HIDE); Sleep(50); continue;
            }
            const HWND foreground = GetForegroundWindow();
            const bool teleportDown = (GetAsyncKeyState(settings.teleportKey) & 0x8000) != 0;
            const bool teleportPressed = teleportDown && !teleportWasDown;
            teleportWasDown = teleportDown;
            const bool aimTeleportDown = (GetAsyncKeyState(settings.aimTeleportKey) & 0x8000) != 0;
            const bool aimTeleportPressed = aimTeleportDown && !aimTeleportWasDown;
            aimTeleportWasDown = aimTeleportDown;
            const bool flightDown = (GetAsyncKeyState(settings.flightKey) & 0x8000) != 0;
            const bool flightPressed = flightDown && !flightWasDown;
            flightWasDown = flightDown;
            if (teleportPressed && foreground == gameWindow && !menuOpen.load() &&
                !CapturingAimKey() && !CapturingTeleportKey() && !CapturingAimTeleportKey() && shared.view)
                esp::WriteTeleportRequest(shared.view);
            if (aimTeleportPressed && foreground == gameWindow && !menuOpen.load() &&
                !CapturingAimKey() && !CapturingTeleportKey() && !CapturingAimTeleportKey() && shared.view)
                esp::WriteAimTeleportRequest(shared.view);
            if (flightPressed && foreground == gameWindow && !menuOpen.load() &&
                !CapturingAimKey() && !CapturingTeleportKey() && !CapturingAimTeleportKey() &&
                !CapturingFlightKey()) {
                settings.flightEnabled = !settings.flightEnabled;
                settings.Save(root / "settings.ini");
                if (shared.view) esp::WritePlayerSettings(shared.view, PlayerFeatureBits(settings), settings.moveSpeedScale,
                    settings.playerTimeScale, settings.jumpHeightScale);
            }
            if (foreground != gameWindow && foreground != hwnd) {
                esp::WriteAim(shared.view, false, 0);
                SetInteractive(hwnd, false);
                ShowWindow(hwnd, SW_HIDE); Sleep(30); continue;
            }
            RECT rect{}; GetClientRect(gameWindow, &rect);
            POINT topLeft{}; ClientToScreen(gameWindow, &topLeft);
            w = static_cast<UINT>(rect.right); h = static_cast<UINT>(rect.bottom);
            if (!w || !h) { Sleep(30); continue; }
            // Wait for compositor capacity or messages, instead of adding an
            // unconditional 8 ms delay to every presented frame.
            const DWORD frameWait = MsgWaitForMultipleObjectsEx(1, &graphics.frameReady, 100,
                QS_ALLINPUT, MWMO_INPUTAVAILABLE);
            if (frameWait == WAIT_FAILED) throw std::runtime_error("Frame pacing wait failed");
            if (frameWait != WAIT_OBJECT_0) continue;
            // Some composition drivers signal capacity immediately, even when
            // Present(1) returns immediately. Enforce a separate 144Hz cadence
            // with a high-resolution waitable timer, without busy polling.
            pacer.Wait();
            graphics.Resize(w, h);
            const RECT placement{topLeft.x, topLeft.y, topLeft.x + rect.right, topLeft.y + rect.bottom};
            if (!EqualRect(&placement, &lastPlacement) || !IsWindowVisible(hwnd)) {
                SetWindowPos(hwnd, HWND_TOPMOST, topLeft.x, topLeft.y, static_cast<int>(w), static_cast<int>(h),
                    SWP_NOACTIVATE | SWP_SHOWWINDOW);
                SetWindowPos(inputWindow, HWND_TOPMOST, topLeft.x, topLeft.y, static_cast<int>(w), static_cast<int>(h),
                    SWP_NOACTIVATE);
                lastPlacement = placement;
            }
            if (!shared.view && GetTickCount64() - lastConnect > 500) {
                lastConnect = GetTickCount64();
                connected = shared.Open(game.pid);
                if (connected) {
                    esp::WriteConfig(shared.view, NeedsTargets(settings), TargetDistance(settings), settings.filterFriendlies);
                    esp::WritePlayerOptions(shared.view, PlayerOptionBits(settings));
                    esp::WritePlayerSettings(shared.view, PlayerFeatureBits(settings), settings.moveSpeedScale,
                        settings.playerTimeScale, settings.jumpHeightScale);
                    Log("D3D11 overlay connected to game-thread skeleton producer");
                }
            }
            esp::Snapshot frame;
            const native_pose::AimOptions aimOptions{settings.aimEnabled, settings.aimDistance, settings.aimFov, settings.aimPart};
            const bool nativeFrame = nativeReader.Build(game.pid, TargetDistance(settings), w, h, frame, &aimOptions);
            const bool fresh = nativeFrame || (shared.view && esp::ReadSnapshot(shared.view, game.pid, frame));
            if (fresh && !nativeFrame) {
                const auto now = std::chrono::steady_clock::now().time_since_epoch();
                smoothing.Apply(frame, std::chrono::duration<double, std::milli>(now).count());
            } else {
                smoothing.Reset();
            }
            ImGui_ImplDX11_NewFrame(); ImGui_ImplWin32_NewFrame(); ImGui::NewFrame();
            auto status = DrawEspFrame(frame, settings, connected, fresh);
            bool open = menuOpen.load();
            if (open) {
                if (DrawEspMenu(open, settings, status, shared.view, dropRateAvailable, dropQualityAvailable)) {
                    settings.Save(root / "settings.ini");
                    dropRateHook.SetEnabled(settings.maxDropRate);
                    dropQualityHook.SetEnabled(settings.maxDropQuality);
                    if (shared.view) esp::WriteConfig(shared.view,
                        NeedsTargets(settings), TargetDistance(settings), settings.filterFriendlies);
                    if (shared.view) esp::WritePlayerOptions(shared.view, PlayerOptionBits(settings));
                    if (shared.view) esp::WritePlayerSettings(shared.view, PlayerFeatureBits(settings), settings.moveSpeedScale,
                        settings.playerTimeScale, settings.jumpHeightScale);
                }
                if (!open) SetInteractive(hwnd, false);
            }
            ForwardInventoryKeyboard();
            const bool aimHeld = nativeFrame && settings.aimEnabled && !menuOpen.load() &&
                !CapturingAimKey() && !CapturingTeleportKey() && !CapturingAimTeleportKey() && !CapturingFlightKey() && foreground == gameWindow &&
                (GetAsyncKeyState(settings.aimKey) & 0x8000);
            esp::WriteAim(shared.view, aimHeld && nativeReader.aimResult.target != 0, settings.aimKey,
                nativeReader.aimResult.pitch, nativeReader.aimResult.yaw, nativeReader.aimResult.target, nativeReader.aimResult.cameraStamp);
            if (aimHeld) {
                if (GetTickCount64() - lastAimLog > 2000) {
                    lastAimLog = GetTickCount64();
                    Log("Aim camera command target=" + std::to_string(nativeReader.aimResult.target) +
                        " angle=" + std::to_string(nativeReader.aimResult.angle));
                }
            }
            ImGui::Render(); graphics.Present();
            if (menuOpen.load()) {
                UpdateMenuRegion();
                ShowWindow(inputWindow, SW_SHOWNOACTIVATE);
            }
            if (++renderedFrames == 1) {
                if (readyEvent) SetEvent(readyEvent);
                Log("FIRST_D3D11_FRAME: native ImGui overlay presented");
            }
            if (GetTickCount64() - lastFrameLog > 5000) {
                lastFrameLog = GetTickCount64();
                Log("D3D11 frame=" + std::to_string(renderedFrames) + " bridge=" + std::to_string(connected) +
                    " fresh=" + std::to_string(fresh) + " targets=" + std::to_string(status.actors) +
                    " bones=" + std::to_string(status.bones) + " boxes=" + std::to_string(status.boxes) +
                    " heads=" + std::to_string(status.heads));
                Log(std::string("Pose backend=") + (nativeFrame ? "native-batch; no Python pose calls; no interpolation" : "legacy"));
            }
        }
    } catch (const std::exception& error) {
        Log(std::string("D3D11 OVERLAY ERROR: ") + error.what());
    }
    // Stop rendering first. The bridge handles this request on its next game-thread callback.
    if (!shared.view && gameWindow) shared.Open(GetCurrentProcessId());
    esp::WriteAim(shared.view, false, 0);
    if (shared.view) esp::RequestShutdown(shared.view);
    nativeReader.Close();
    SetInteractive(hwnd, false);
    if (hwnd) {
        UnregisterHotKey(hwnd, 1); UnregisterHotKey(hwnd, 3);
        ShowWindow(hwnd, SW_HIDE);
    }
    if (dx11Initialized) ImGui_ImplDX11_Shutdown();
    if (win32Initialized) ImGui_ImplWin32_Shutdown();
    if (ImGui::GetCurrentContext()) ImGui::DestroyContext();
    graphics.Shutdown();
    if (IsWindow(hwnd)) DestroyWindow(hwnd);
    if (IsWindow(inputWindow)) DestroyWindow(inputWindow);
    inputWindow = nullptr;
    const bool drawingClassRemoved = !classRegistered || UnregisterClassW(L"BL4BorderlandsESP_D3D11", GetModuleHandleW(nullptr));
    const bool inputClassRemoved = !inputClassRegistered || UnregisterClassW(L"BL4BorderlandsESP_MenuInput", GetModuleHandleW(nullptr));
    const bool classRemoved = drawingClassRemoved && inputClassRemoved;
    if (shared.view) {
        const ULONGLONG deadline = GetTickCount64() + 3000;
        while (GetTickCount64() < deadline &&
            esp::ReadConfigControl(shared.view) != esp::ShutdownAck) Sleep(10);
        if (esp::ReadConfigControl(shared.view) == esp::ShutdownAck)
            Log("Bridge acknowledged shutdown: hooks removed; mapping release requested");
        else
            Log("Bridge shutdown acknowledgement timed out; renderer unloads, bridge cleanup unconfirmed");
        shared.Close();
    }
    if (!dropRateHook.Restore()) Log("Drop-rate hook restore failed: " + dropRateHook.Error());
    if (!dropQualityHook.Restore()) Log("Drop-quality hook restore failed: " + dropQualityHook.Error());
    if (!classRemoved) {
        // A window procedure in a registered class must never point at unloaded code.
        Log("Window class removal failed; DLL kept loaded to avoid a dangling callback");
    }
    if (classRemoved) Log("D3D11 overlay stopped cleanly; releasing DLL");
    if (readyEvent) { CloseHandle(readyEvent); readyEvent = nullptr; }
    return classRemoved ? 0 : ERROR_BUSY;
}

static DWORD WINAPI RenderThread(void*) {
    HMODULE workerReference = nullptr;
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,
        reinterpret_cast<LPCWSTR>(&RenderThread), &workerReference))
        return 0;

    const DWORD result = RunOverlay();
    // The loader reference belongs to the injected module; workerReference keeps
    // the code mapped until FreeLibraryAndExitThread atomically exits this thread.
    if (result != ERROR_BUSY) FreeLibrary(thisModule);
    FreeLibraryAndExitThread(workerReference, result);
}

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        thisModule = module; DisableThreadLibraryCalls(module);
        HANDLE thread = CreateThread(nullptr, 0, RenderThread, nullptr, 0, nullptr);
        if (thread) CloseHandle(thread);
    }
    return TRUE;
}
