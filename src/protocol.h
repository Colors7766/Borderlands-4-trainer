#pragma once
#include <windows.h>
#include <cstdint>
#include <cmath>
#include <cstring>
#include <vector>

namespace esp {
constexpr uint32_t Magic = 0x34505342;
constexpr uint32_t ConfigMagic = 0x43455342;
constexpr uint32_t Version = 6;
constexpr uint32_t BoxFlag = 0x80000000u;
constexpr uint32_t HeadFlag = 0x40000000u;
constexpr uint32_t VitalsFlag = 0x80000000u;
constexpr uint32_t FilterFriendlies = 0x01000000u;
constexpr uint32_t TeleportRequest = 0x02000000u;
constexpr uint32_t AimTeleportRequest = 0x04000000u;
constexpr uint32_t ShutdownRequest = 0x80000000u;
constexpr uint32_t ShutdownAck = 0x40000000u;
constexpr uint32_t PlayerGodMode = 0x1u;
constexpr uint32_t PlayerInfiniteHealth = 0x2u;
constexpr uint32_t PlayerInfiniteArmor = 0x4u;
constexpr uint32_t WeaponInfiniteAmmo = 0x8u;
constexpr uint32_t WeaponNoReload = 0x10u;
constexpr uint32_t WeaponNoSpread = 0x20u;
constexpr uint32_t WeaponNoRecoil = 0x40u;
constexpr uint32_t WeaponGuaranteedCritical = 0x80u;
constexpr uint32_t WeaponOneShot = 0x100u;
constexpr uint32_t WeaponMagicBullet = 0x200u;
constexpr uint32_t MagicBulletFovShift = 10u;
constexpr uint32_t PlayerInfiniteJump = 0x01u;
constexpr uint32_t PlayerInfiniteGlide = 0x02u;
constexpr uint32_t PlayerNoSkillCooldown = 0x04u;
constexpr uint32_t PlayerInfiniteSkillDuration = 0x08u;
constexpr uint32_t PlayerNoGrenadeCooldown = 0x10u;
constexpr uint32_t PlayerNoToolCooldown = 0x20u;
constexpr uint32_t PlayerFlight = 0x40u;
constexpr uint32_t WeaponNoCharge = 0x80u; // PlayerSettings.features
constexpr uint32_t WeaponProjectileSpeedShift = 8u;
constexpr uint32_t PlayerOptionMask = 0x00ffffffu;
constexpr size_t MaxSegments = 8192;
constexpr size_t MaxNames = 64;
enum Status : uint32_t { Waiting = 1, Active = 2, Error = 3, Disabled = 4 };
struct Header {
    uint32_t magic, version, sequence, pid, width, height;
    uint64_t timestamp;
    uint32_t segmentCount, actorCount, status, nameCount;
    float cameraFov;
    uint32_t reserved;
    char message[256];
};
struct Segment { float x1, y1, x2, y2, distance; uint32_t flags; };
struct NameLabel { float x, y, distance; uint32_t actorId; char text[64]; };
struct Config {
    uint32_t magic, version, sequence, enabled;
    float maxDistance;
    uint32_t actorLimit;
    float updateHz;
    uint32_t reserved, padding[8];
};
struct PlayerSettings {
    uint32_t features;
    float moveSpeedScale, playerTimeScale, jumpHeightScale;
};
struct InventoryTransfer {
    uint32_t requestSequence, requestType;
    uint64_t requestAmount;
    uint32_t responseSequence, responseStatus;
    uint64_t values[2];
};
constexpr size_t NamesOffset = sizeof(Header) + sizeof(Segment) * MaxSegments;
constexpr size_t ConfigOffset = NamesOffset + sizeof(NameLabel) * MaxNames;
constexpr size_t PlayerSettingsOffset = ConfigOffset + sizeof(Config);
constexpr size_t InventoryOffset = PlayerSettingsOffset + sizeof(PlayerSettings);
constexpr size_t MappingSize = InventoryOffset + sizeof(InventoryTransfer);
static_assert(sizeof(Header) == 312);
static_assert(sizeof(Segment) == 24);
static_assert(sizeof(NameLabel) == 80);
static_assert(sizeof(Config) == 64);
static_assert(sizeof(PlayerSettings) == 16);
static_assert(sizeof(InventoryTransfer) == 40);
struct Snapshot { Header header{}; std::vector<Segment> segments; std::vector<NameLabel> names; };

inline void WriteAim(void* mapping, bool active, uint32_t key, float pitchDelta = 0, float yawDelta = 0, uint32_t target = 0, uint32_t cameraStamp = 0) {
    if (!mapping) return;
    auto* config = reinterpret_cast<Config*>(static_cast<char*>(mapping) + ConfigOffset);
    if (config->magic != ConfigMagic || config->version != Version) return;
    auto* fields = config->padding;
    auto* seq = reinterpret_cast<volatile LONG*>(fields + 1);
    const LONG current = InterlockedCompareExchange(seq, 0, 0);
    const LONG next = (current + 2) & ~1L;
    InterlockedExchange(seq, next | 1);
    fields[0] = 0x41455342; fields[2] = active ? ((cameraStamp << 1) | 1u) : 0u; fields[3] = key;
    fields[4] = static_cast<uint32_t>(GetTickCount64());
    std::memcpy(fields + 5, &pitchDelta, 4); std::memcpy(fields + 6, &yawDelta, 4); fields[7] = target;
    MemoryBarrier(); InterlockedExchange(seq, next);
}

// One producer, one reader. Never display an in-progress or stale frame.
inline bool ReadSnapshot(const void* view, DWORD pid, Snapshot& out) {
    const auto* source = static_cast<const Header*>(view);
    for (int attempt = 0; attempt < 3; ++attempt) {
        const uint32_t before = *reinterpret_cast<const volatile uint32_t*>(&source->sequence);
        if (before & 1) continue;
        MemoryBarrier();
        Header h{};
        std::memcpy(&h, source, sizeof(h));
        if (h.magic != Magic || h.version != Version || h.pid != pid ||
            h.segmentCount > MaxSegments || h.nameCount > MaxNames || h.width > 32768 || h.height > 32768) return false;
        std::vector<Segment> lines(h.segmentCount);
        if (!lines.empty()) std::memcpy(lines.data(), source + 1, lines.size() * sizeof(Segment));
        std::vector<NameLabel> names(h.nameCount);
        if (!names.empty()) std::memcpy(names.data(), static_cast<const char*>(view) + NamesOffset,
            names.size() * sizeof(NameLabel));
        MemoryBarrier();
        const uint32_t after = *reinterpret_cast<const volatile uint32_t*>(&source->sequence);
        if (before != after || (after & 1)) continue;
        const uint64_t now = GetTickCount64();
        if (h.timestamp > now || now - h.timestamp > 750) return false;
        h.message[255] = '\0';
        for (const auto& s : lines) {
            if (!std::isfinite(s.x1) || !std::isfinite(s.y1) || !std::isfinite(s.x2) ||
                !std::isfinite(s.y2) || !std::isfinite(s.distance) || s.distance < 0 ||
                std::abs(s.x1) > 2000000 || std::abs(s.y1) > 2000000 ||
                std::abs(s.x2) > 2000000 || std::abs(s.y2) > 2000000) return false;
        }
        for (const auto& name : names) {
            if (!std::isfinite(name.x) || !std::isfinite(name.y) || !std::isfinite(name.distance) || name.distance < 0 ||
                std::abs(name.x) > 2000000 || std::abs(name.y) > 2000000 || !std::memchr(name.text, '\0', sizeof(name.text))) return false;
        }
        out.header = h;
        out.segments = std::move(lines);
        out.names = std::move(names);
        return true;
    }
    return false;
}

inline void WriteConfig(void* mapping, bool enabled, float distance, bool filterFriendlies) {
    auto* config = reinterpret_cast<Config*>(static_cast<char*>(mapping) + ConfigOffset);
    if (config->magic != ConfigMagic || config->version != Version) return;
    auto* seq = reinterpret_cast<volatile LONG*>(&config->sequence);
    const LONG current = InterlockedCompareExchange(seq, 0, 0);
    const LONG next = (current + 2) & ~1L;
    InterlockedExchange(seq, next | 1);
    config->enabled = enabled ? 1u : 0u;
    config->maxDistance = distance;
    config->reserved = (config->reserved & ~FilterFriendlies) | (filterFriendlies ? FilterFriendlies : 0u);
    MemoryBarrier();
    InterlockedExchange(seq, next);
}

inline uint32_t ReadConfigControl(const void* mapping) {
    const auto* config = reinterpret_cast<const Config*>(static_cast<const char*>(mapping) + ConfigOffset);
    if (config->magic != ConfigMagic || config->version != Version) return 0;
    auto* seq = reinterpret_cast<volatile LONG*>(const_cast<uint32_t*>(&config->sequence));
    for (int attempt = 0; attempt < 3; ++attempt) {
        const LONG before = InterlockedCompareExchange(seq, 0, 0);
        if (before & 1) continue;
        MemoryBarrier();
        const uint32_t control = config->reserved;
        MemoryBarrier();
        const LONG after = InterlockedCompareExchange(seq, 0, 0);
        if (before == after && !(after & 1)) return control;
    }
    return 0;
}

inline void WritePlayerOptions(void* mapping, uint32_t options) {
    auto* config = reinterpret_cast<Config*>(static_cast<char*>(mapping) + ConfigOffset);
    if (config->magic != ConfigMagic || config->version != Version) return;
    auto* seq = reinterpret_cast<volatile LONG*>(&config->sequence);
    const LONG current = InterlockedCompareExchange(seq, 0, 0);
    const LONG next = (current + 2) & ~1L;
    InterlockedExchange(seq, next | 1);
    config->reserved = (config->reserved & (ShutdownRequest | ShutdownAck | TeleportRequest | AimTeleportRequest | FilterFriendlies)) | (options & PlayerOptionMask);
    MemoryBarrier();
    InterlockedExchange(seq, next);
}

inline void WriteTeleportRequest(void* mapping) {
    auto* config = reinterpret_cast<Config*>(static_cast<char*>(mapping) + ConfigOffset);
    if (config->magic != ConfigMagic || config->version != Version) return;
    auto* seq = reinterpret_cast<volatile LONG*>(&config->sequence);
    const LONG current = InterlockedCompareExchange(seq, 0, 0);
    const LONG next = (current + 2) & ~1L;
    InterlockedExchange(seq, next | 1);
    config->reserved |= TeleportRequest;
    MemoryBarrier();
    InterlockedExchange(seq, next);
}

inline void WriteAimTeleportRequest(void* mapping) {
    auto* config = reinterpret_cast<Config*>(static_cast<char*>(mapping) + ConfigOffset);
    if (config->magic != ConfigMagic || config->version != Version) return;
    auto* seq = reinterpret_cast<volatile LONG*>(&config->sequence);
    const LONG current = InterlockedCompareExchange(seq, 0, 0);
    const LONG next = (current + 2) & ~1L;
    InterlockedExchange(seq, next | 1);
    config->reserved |= AimTeleportRequest;
    MemoryBarrier();
    InterlockedExchange(seq, next);
}

inline uint32_t ReadPlayerOptions(const void* mapping) {
    return ReadConfigControl(mapping) & PlayerOptionMask;
}

inline void WritePlayerSettings(void* mapping, uint32_t features, float moveSpeed, float playerTime, float jumpHeight) {
    auto* config = reinterpret_cast<Config*>(static_cast<char*>(mapping) + ConfigOffset);
    if (config->magic != ConfigMagic || config->version != Version) return;
    auto* seq = reinterpret_cast<volatile LONG*>(&config->sequence);
    const LONG current = InterlockedCompareExchange(seq, 0, 0);
    const LONG next = (current + 2) & ~1L;
    InterlockedExchange(seq, next | 1);
    auto* settings = reinterpret_cast<PlayerSettings*>(static_cast<char*>(mapping) + PlayerSettingsOffset);
    settings->features = features;
    settings->moveSpeedScale = moveSpeed;
    settings->playerTimeScale = playerTime;
    settings->jumpHeightScale = jumpHeight;
    MemoryBarrier();
    InterlockedExchange(seq, next);
}

inline void WriteCurrencyAddRequest(void* mapping, uint32_t type, uint32_t amount) {
    if (!mapping || type >= 2 || !amount) return;
    auto* transfer = reinterpret_cast<InventoryTransfer*>(static_cast<char*>(mapping) + InventoryOffset);
    auto* seq = reinterpret_cast<volatile LONG*>(&transfer->requestSequence);
    const LONG current = InterlockedCompareExchange(seq, 0, 0);
    const LONG next = (current + 2) & ~1L;
    InterlockedExchange(seq, next | 1);
    transfer->requestType = type;
    transfer->requestAmount = amount;
    MemoryBarrier();
    InterlockedExchange(seq, next);
}

inline bool ReadInventoryState(const void* mapping, uint64_t values[2], uint32_t& sequence, uint32_t& status) {
    if (!mapping) return false;
    const auto* transfer = reinterpret_cast<const InventoryTransfer*>(static_cast<const char*>(mapping) + InventoryOffset);
    auto* seq = reinterpret_cast<volatile LONG*>(const_cast<uint32_t*>(&transfer->responseSequence));
    for (int attempt = 0; attempt < 3; ++attempt) {
        const LONG before = InterlockedCompareExchange(seq, 0, 0);
        if (before & 1) continue;
        MemoryBarrier();
        uint64_t copy[2]{};
        std::memcpy(copy, transfer->values, sizeof(copy));
        const uint32_t currentStatus = transfer->responseStatus;
        MemoryBarrier();
        const LONG after = InterlockedCompareExchange(seq, 0, 0);
        if (before == after && !(after & 1)) {
            std::memcpy(values, copy, sizeof(copy));
            sequence = static_cast<uint32_t>(after);
            status = currentStatus;
            return true;
        }
    }
    return false;
}

inline void RequestShutdown(void* mapping) {
    auto* config = reinterpret_cast<Config*>(static_cast<char*>(mapping) + ConfigOffset);
    if (config->magic != ConfigMagic || config->version != Version) return;
    auto* seq = reinterpret_cast<volatile LONG*>(&config->sequence);
    const LONG current = InterlockedCompareExchange(seq, 0, 0);
    const LONG next = (current + 2) & ~1L;
    InterlockedExchange(seq, next | 1);
    config->enabled = 0;
    config->reserved = ShutdownRequest;
    MemoryBarrier();
    InterlockedExchange(seq, next);
}

inline void AcknowledgeShutdown(void* mapping) {
    auto* config = reinterpret_cast<Config*>(static_cast<char*>(mapping) + ConfigOffset);
    if (config->magic != ConfigMagic || config->version != Version) return;
    auto* seq = reinterpret_cast<volatile LONG*>(&config->sequence);
    const LONG current = InterlockedCompareExchange(seq, 0, 0);
    const LONG next = (current + 2) & ~1L;
    InterlockedExchange(seq, next | 1);
    config->enabled = 0;
    config->reserved = ShutdownAck;
    MemoryBarrier();
    InterlockedExchange(seq, next);
}
}
