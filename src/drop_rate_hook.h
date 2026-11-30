#pragma once
#include <windows.h>
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <iterator>
#include <string>
#include <vector>

class DropRateHook {
public:
    ~DropRateHook() { Restore(); }

    bool Install() {
        if (installed_) return true;
        HMODULE image = GetModuleHandleW(L"Borderlands4.exe");
        if (!image) return Fail("game image not found");
        const std::vector<int> pattern = {
            0x0F, 0x57, 0xC0, 0xF3, 0x0F, 0x2A, 0xC5, 0xF3, 0x0F, 0x5E,
            -1, -1, 0x0F, 0x2E, -1, 0x76, -1, -1, 0x0F, 0x2E, -1, 0x73
        };
        BYTE* address = nullptr;
        if (!FindUnique(image, pattern, address))
            return Fail("drop-rate signature is absent or not unique");

        static constexpr BYTE expected[] = {0x0F, 0x57, 0xC0, 0xF3, 0x0F, 0x2A, 0xC5};
        if (std::memcmp(address, expected, sizeof(expected)) != 0)
            return Fail("drop-rate instruction bytes did not match the signature");

        site_.address = address;
        site_.length = sizeof(expected);
        std::memcpy(site_.original.data(), address, site_.length);
        site_.cave = AllocateNear(address);
        if (!site_.cave) return Fail("nearby executable memory allocation failed");
        if (!BuildTrampoline() || !Patch()) {
            if (!site_.patched && site_.cave) {
                VirtualFree(site_.cave, 0, MEM_RELEASE);
                site_.cave = nullptr;
                site_.flag = nullptr;
            }
            return Fail("drop-rate trampoline installation failed");
        }
        installed_ = true;
        SetEnabled(false);
        return true;
    }

    bool Available() const { return installed_; }
    const std::string& Error() const { return error_; }

    void SetEnabled(bool enabled) {
        if (installed_ && site_.flag)
            InterlockedExchange(reinterpret_cast<volatile LONG*>(site_.flag), enabled ? 1 : 0);
    }

    bool Restore() {
        if (site_.flag) InterlockedExchange(reinterpret_cast<volatile LONG*>(site_.flag), 0);
        if (site_.patched && !RestorePatch()) {
            error_ = "could not restore the original drop-rate instruction";
            installed_ = false;
            return false;
        }
        installed_ = false;
        // Keep the tiny cave until process exit so a thread already inside it cannot race a free.
        return true;
    }

private:
    struct Site {
        BYTE* address = nullptr;
        size_t length = 0;
        std::array<BYTE, 8> original{};
        BYTE* cave = nullptr;
        BYTE* flag = nullptr;
        bool patched = false;
    } site_;
    bool installed_ = false;
    std::string error_;

    bool Fail(const char* message) {
        error_ = message;
        return false;
    }

    static bool FindUnique(HMODULE image, const std::vector<int>& pattern, BYTE*& result) {
        auto* base = reinterpret_cast<BYTE*>(image);
        auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(base);
        if (dos->e_magic != IMAGE_DOS_SIGNATURE) return false;
        auto* nt = reinterpret_cast<IMAGE_NT_HEADERS64*>(base + dos->e_lfanew);
        if (nt->Signature != IMAGE_NT_SIGNATURE || nt->OptionalHeader.Magic != IMAGE_NT_OPTIONAL_HDR64_MAGIC)
            return false;

        size_t matches = 0;
        auto* section = IMAGE_FIRST_SECTION(nt);
        for (WORD index = 0; index < nt->FileHeader.NumberOfSections; ++index, ++section) {
            if (!(section->Characteristics & IMAGE_SCN_MEM_EXECUTE)) continue;
            const size_t size = std::max(section->Misc.VirtualSize, section->SizeOfRawData);
            if (section->VirtualAddress >= nt->OptionalHeader.SizeOfImage ||
                size > nt->OptionalHeader.SizeOfImage - section->VirtualAddress || size < pattern.size())
                continue;
            BYTE* start = base + section->VirtualAddress;
            size_t offset = 0;
            while (offset + pattern.size() <= size) {
                auto* candidate = static_cast<BYTE*>(std::memchr(start + offset,
                    static_cast<unsigned char>(pattern.front()), size - offset - pattern.size() + 1));
                if (!candidate) break;
                offset = static_cast<size_t>(candidate - start) + 1;
                bool match = true;
                for (size_t byte = 0; byte < pattern.size(); ++byte) {
                    if (pattern[byte] >= 0 && candidate[byte] != static_cast<BYTE>(pattern[byte])) {
                        match = false;
                        break;
                    }
                }
                if (!match) continue;
                result = candidate;
                if (++matches > 1) return false;
            }
        }
        return matches == 1;
    }

    static BYTE* AllocateNear(BYTE* address) {
        SYSTEM_INFO info{};
        GetSystemInfo(&info);
        const uintptr_t granularity = info.dwAllocationGranularity;
        const uintptr_t target = reinterpret_cast<uintptr_t>(address) & ~(granularity - 1);
        const uintptr_t minimum = reinterpret_cast<uintptr_t>(info.lpMinimumApplicationAddress);
        const uintptr_t maximum = reinterpret_cast<uintptr_t>(info.lpMaximumApplicationAddress);
        for (uintptr_t distance = granularity; distance < 0x70000000ull; distance += granularity) {
            for (int direction : {-1, 1}) {
                if (direction < 0 && target < minimum + distance) continue;
                if (direction > 0 && target > maximum - distance) continue;
                const uintptr_t candidate = direction < 0 ? target - distance : target + distance;
                if (auto* memory = static_cast<BYTE*>(VirtualAlloc(reinterpret_cast<void*>(candidate), 0x2000,
                    MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE))) return memory;
            }
        }
        return nullptr;
    }

    bool BuildTrampoline() {
        std::vector<BYTE> code = {0x0F, 0x57, 0xC0, 0x50, 0x48, 0xB8};
        const uint64_t flagAddress = reinterpret_cast<uint64_t>(site_.cave + 0x1000);
        const size_t addressOffset = code.size();
        code.resize(code.size() + sizeof(flagAddress));
        std::memcpy(code.data() + addressOffset, &flagAddress, sizeof(flagAddress));
        const BYTE tail[] = {
            0x83, 0x38, 0x01, 0x74, 0x04, 0xF3, 0x0F, 0x2A, 0xC5, 0x58, 0xE9, 0, 0, 0, 0
        };
        code.insert(code.end(), std::begin(tail), std::end(tail));
        const int64_t jumpBack = reinterpret_cast<intptr_t>(site_.address + site_.length) -
            reinterpret_cast<intptr_t>(site_.cave + code.size());
        if (jumpBack < INT32_MIN || jumpBack > INT32_MAX) return false;
        const int32_t relative = static_cast<int32_t>(jumpBack);
        std::memcpy(code.data() + code.size() - sizeof(relative), &relative, sizeof(relative));
        std::memcpy(site_.cave, code.data(), code.size());
        site_.flag = site_.cave + 0x1000;
        DWORD previous = 0;
        if (!VirtualProtect(site_.cave, 0x1000, PAGE_EXECUTE_READ, &previous)) return false;
        FlushInstructionCache(GetCurrentProcess(), site_.cave, code.size());
        return true;
    }

    static bool WriteBytes(BYTE* destination, const BYTE* bytes, size_t size) {
        DWORD previous = 0;
        if (!VirtualProtect(destination, size, PAGE_EXECUTE_READWRITE, &previous)) return false;
        std::memcpy(destination, bytes, size);
        FlushInstructionCache(GetCurrentProcess(), destination, size);
        DWORD ignored = 0;
        VirtualProtect(destination, size, previous, &ignored);
        return true;
    }

    bool Patch() {
        std::array<BYTE, 8> bytes{};
        bytes[0] = 0xE9;
        const int64_t displacement = reinterpret_cast<intptr_t>(site_.cave) -
            reinterpret_cast<intptr_t>(site_.address + 5);
        if (displacement < INT32_MIN || displacement > INT32_MAX) return false;
        const int32_t relative = static_cast<int32_t>(displacement);
        std::memcpy(bytes.data() + 1, &relative, sizeof(relative));
        std::fill(bytes.begin() + 5, bytes.begin() + site_.length, static_cast<BYTE>(0x90));
        if (std::memcmp(site_.address, site_.original.data(), site_.length) != 0 ||
            !WriteBytes(site_.address, bytes.data(), site_.length)) return false;
        site_.patched = true;
        return true;
    }

    bool RestorePatch() {
        if (!WriteBytes(site_.address, site_.original.data(), site_.length)) return false;
        site_.patched = false;
        return true;
    }
};
