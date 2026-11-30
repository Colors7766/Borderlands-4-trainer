#pragma once
#include "protocol.h"
#include <array>
#include <algorithm>
#include <cstddef>
#include <limits>
#include <string>

namespace native_pose {
constexpr uint32_t Magic = 0x4E505342, Version = 3;
constexpr size_t MaxActors = 64, MaxEdges = 256;
struct RegistryHeader {
    uint32_t magic, version, sequence, pid;
    uint64_t timestamp, camera, cameraClass;
    uint32_t cameraIndex, povOffset, count, width, height, reserved;
    uint64_t controller, controllerClass;
    uint32_t controllerIndex, controlRotationOffset, reserved1, reserved2;
};
struct Edge { uint16_t parent, child; uint32_t draw; };
struct Actor {
    uint64_t mesh, meshClass, asset, actor, actorClass;
    uint32_t objectIndex, id, boneCount, edgeCount, arraysOffset, indexOffset, transformOffset, actorIndex, reserved;
    uint16_t head, neck, healthOffset, deadValue, chest, pelvis, deathOffset, aliveDeathType;
    uint32_t aimFallback;
    char name[64];
    Edge edges[MaxEdges];
};
struct Registry { RegistryHeader header; Actor actors[MaxActors]; };
static_assert(sizeof(RegistryHeader) == 96 && sizeof(Actor) == 2208 && offsetof(Actor, edges) == 160);
struct Vec3 { double x, y, z; };
struct Transform { double q[4], t[4], s[4]; };
static_assert(sizeof(Transform) == 96);
struct Array { uint64_t data; int32_t count, capacity; };
inline HANDLE& MemoryProcess() { static thread_local HANDLE process = GetCurrentProcess(); return process; }
inline bool Read(uint64_t address, void* destination, size_t size) {
    if (address < 0x10000 || size > 4 * 1024 * 1024) return false;
    SIZE_T copied = 0;
    return ReadProcessMemory(MemoryProcess(), reinterpret_cast<void*>(address), destination, size, &copied) && copied == size;
}
template<class T> inline T At(const void* base, size_t offset) {
    T out{}; std::memcpy(&out, static_cast<const char*>(base) + offset, sizeof(out)); return out;
}
inline bool Valid(const Transform& value) {
    double norm = 0;
    for (int i = 0; i < 4; ++i) { if (!std::isfinite(value.q[i])) return false; norm += value.q[i] * value.q[i]; }
    if (std::abs(norm - 1) > 0.01) return false;
    for (int i = 0; i < 3; ++i)
        if (!std::isfinite(value.t[i]) || std::abs(value.t[i]) > 1e9 ||
            !std::isfinite(value.s[i]) || std::abs(value.s[i]) > 1000) return false;
    return true;
}
inline Vec3 World(const Transform& tr, Vec3 point) {
    const double x = point.x * tr.s[0], y = point.y * tr.s[1], z = point.z * tr.s[2];
    const double a = 2 * (tr.q[1] * z - tr.q[2] * y), b = 2 * (tr.q[2] * x - tr.q[0] * z), c = 2 * (tr.q[0] * y - tr.q[1] * x);
    return {x + tr.q[3] * a + tr.q[1] * c - tr.q[2] * b + tr.t[0],
        y + tr.q[3] * b + tr.q[2] * a - tr.q[0] * c + tr.t[1],
        z + tr.q[3] * c + tr.q[0] * b - tr.q[1] * a + tr.t[2]};
}
struct Camera {
    Vec3 location, rotation, forward, right, up;
    double halfWidth = 0, halfHeight = 0, focal = 0;
    bool Init(const void* pov, uint32_t width, uint32_t height) {
        location = At<Vec3>(pov, 0);
        rotation = At<Vec3>(pov, 24);
        const float fov = At<float>(pov, 48);
        if (!width || !height || !std::isfinite(fov) || fov < 5 || fov > 175 ||
            At<uint8_t>(pov, 164) != 0) return false;
        for (double value : {location.x, location.y, location.z, rotation.x, rotation.y, rotation.z})
            if (!std::isfinite(value)) return false;
        constexpr double rad = 3.14159265358979323846 / 180;
        const double sp = sin(rotation.x * rad), cp = cos(rotation.x * rad), sy = sin(rotation.y * rad), cy = cos(rotation.y * rad),
            sr = sin(rotation.z * rad), cr = cos(rotation.z * rad);
        forward = {cp * cy, cp * sy, sp}; right = {sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp};
        up = {-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp};
        halfWidth = width / 2.0; halfHeight = height / 2.0;
        focal = halfWidth / tan(fov * rad / 2);
        return true;
    }
    bool Project(Vec3 world, float& x, float& y) const {
        const Vec3 delta{world.x - location.x, world.y - location.y, world.z - location.z};
        const auto dot = [&](Vec3 axis) { return delta.x * axis.x + delta.y * axis.y + delta.z * axis.z; };
        const double depth = dot(forward);
        if (depth <= 1 || !std::isfinite(depth)) return false;
        x = static_cast<float>(halfWidth + dot(right) * focal / depth);
        y = static_cast<float>(halfHeight - dot(up) * focal / depth);
        return std::isfinite(x) && std::isfinite(y) && std::abs(x) < 2e6 && std::abs(y) < 2e6;
    }
};

struct AimOptions { bool enabled = false; float distance = 150, fov = 8; int part = 0; };
struct AimResult { uint32_t target = 0, cameraStamp = 0; float pitch = 0, yaw = 0; double angle = 180; };
inline double WrapAngle(double angle) { return std::remainder(angle, 360.0); }
inline void ConsiderAim(const Camera& camera, Vec3 target, uint32_t id, const AimOptions& options, AimResult& result) {
    const Vec3 delta{target.x - camera.location.x, target.y - camera.location.y, target.z - camera.location.z};
    const double length = std::hypot(std::hypot(delta.x, delta.y), delta.z);
    if (!options.enabled || !std::isfinite(length) || length < 1 || length / 100 > options.distance) return;
    constexpr double deg = 180 / 3.14159265358979323846;
    const double dot = (delta.x * camera.forward.x + delta.y * camera.forward.y + delta.z * camera.forward.z) / length;
    const double angle = std::acos(std::clamp(dot, -1.0, 1.0)) * deg;
    if (angle > options.fov || angle >= result.angle) return;
    result.target = id; result.angle = angle;
    result.pitch = static_cast<float>(WrapAngle(std::atan2(delta.z, std::hypot(delta.x, delta.y)) * deg - camera.rotation.x));
    result.yaw = static_cast<float>(WrapAngle(std::atan2(delta.y, delta.x) * deg - camera.rotation.y));
}

class Reader {
public:
    AimResult aimResult;
    uint32_t lastWrittenStamp = 0;
    bool hasWrittenStamp = false;
    RegistryHeader aimContext{};
    bool ApplyAim() {
        if (!aimResult.target || !aimContext.controller || MemoryProcess() != GetCurrentProcess() ||
            (hasWrittenStamp && lastWrittenStamp == aimResult.cameraStamp) ||
            aimContext.controlRotationOffset < 40 || aimContext.controlRotationOffset > 65536 ||
            !std::isfinite(aimResult.pitch) || !std::isfinite(aimResult.yaw) ||
            std::abs(aimResult.pitch) > 90 || std::abs(aimResult.yaw) > 90) return false;
        std::array<char, 40> identity{};
        if (!Read(aimContext.controller, identity.data(), identity.size()) ||
            At<uint64_t>(identity.data(), 16) != aimContext.controllerClass ||
            At<uint32_t>(identity.data(), 12) != aimContext.controllerIndex) return false;
        const uint64_t address = aimContext.controller + aimContext.controlRotationOffset;
        Vec3 rotation{};
        if (!Read(address, &rotation, sizeof(rotation)) || !std::isfinite(rotation.x) ||
            !std::isfinite(rotation.y) || !std::isfinite(rotation.z)) return false;
        rotation.x = std::clamp(WrapAngle(rotation.x) + aimResult.pitch, -89.0, 89.0);
        rotation.y = WrapAngle(rotation.y + aimResult.yaw);
        SIZE_T written = 0;
        if (!WriteProcessMemory(GetCurrentProcess(), reinterpret_cast<void*>(address), &rotation, sizeof(rotation), &written) || written != sizeof(rotation)) return false;
        Vec3 actual{};
        if (!Read(address, &actual, sizeof(actual)) || std::abs(actual.x - rotation.x) > 0.001 ||
            std::abs(WrapAngle(actual.y - rotation.y)) > 0.001) return false;
        hasWrittenStamp = true; lastWrittenStamp = aimResult.cameraStamp;
        return true;
    }
    ~Reader() { Close(); }
    void Close() {
        if (view) UnmapViewOfFile(view);
        if (handle) CloseHandle(handle);
        view = nullptr; handle = nullptr;
    }
    bool Open(DWORD pid) {
        if (view) return true;
        const auto name = L"Local\\BL4BorderlandsESP_Native_" + std::to_wstring(pid);
        handle = OpenFileMappingW(FILE_MAP_READ, FALSE, name.c_str());
        if (!handle) return false;
        view = MapViewOfFile(handle, FILE_MAP_READ, 0, 0, sizeof(Registry));
        if (!view) { Close(); return false; }
        return true;
    }
    bool Build(DWORD pid, float maxDistance, uint32_t width, uint32_t height, esp::Snapshot& frame, const AimOptions* aim = nullptr) {
        aimResult = {};
        aimContext = {};
        if (!Open(pid)) return false;
        RegistryHeader header{};
        bool copied = false;
        for (int attempt = 0; attempt < 3; ++attempt) {
            const auto before = At<uint32_t>(view, 8);
            if (before & 1) continue;
            MemoryBarrier();
            std::memcpy(&header, view, sizeof(header));
            if (header.magic != Magic || header.version != Version || header.pid != pid || header.count > MaxActors) return false;
            actors.resize(header.count);
            if (header.count) std::memcpy(actors.data(), static_cast<const char*>(view) + sizeof(header), header.count * sizeof(Actor));
            MemoryBarrier();
            if (before == At<uint32_t>(view, 8)) { copied = true; break; }
        }
        const auto now = GetTickCount64();
        if (!copied || header.timestamp > now || now - header.timestamp > 2000) return false;
        frame = {};
        frame.header.magic = esp::Magic; frame.header.version = esp::Version; frame.header.pid = pid;
        frame.header.width = width; frame.header.height = height; frame.header.timestamp = now;
        frame.header.status = esp::Active;
        if (!header.camera) return false;
        if (!header.count) return true;
        std::array<char, 40> identity{};
        if (!Read(header.camera, identity.data(), identity.size()) || At<uint64_t>(identity.data(), 16) != header.cameraClass ||
            At<uint32_t>(identity.data(), 12) != header.cameraIndex || header.povOffset > 65536) return false;
        std::array<char, 168> pov{};
        if (!Read(header.camera + header.povOffset, pov.data(), pov.size())) return false;
        if (header.povOffset < 16 || !Read(header.camera + header.povOffset - 16, &aimResult.cameraStamp, sizeof(uint32_t))) return false;
        Camera camera;
        if (!camera.Init(pov.data(), width, height)) return false;
        aimContext = header;
        const float horizontalFov = At<float>(pov.data(), 48);
        frame.header.cameraFov = horizontalFov;
        for (const auto& actor : actors) {
            if (actor.boneCount < 2 || actor.boneCount > 2048 || actor.edgeCount > MaxEdges ||
                actor.arraysOffset != 0x6d0 || actor.indexOffset != 0x718 || actor.transformOffset != 0x240) continue;
            std::array<char, 0x730> component{};
            if (!Read(actor.mesh, component.data(), component.size()) || At<uint64_t>(component.data(), 16) != actor.meshClass ||
                At<uint32_t>(component.data(), 12) != actor.objectIndex || At<uint64_t>(component.data(), 0x658) != actor.asset) continue;
            if (actor.healthOffset) {
                std::array<char,40> actorIdentity{};
                uint8_t health = 0xff;
                if (!Read(actor.actor, actorIdentity.data(), actorIdentity.size()) ||
                    At<uint64_t>(actorIdentity.data(), 16) != actor.actorClass ||
                    At<uint32_t>(actorIdentity.data(), 12) != actor.actorIndex ||
                    !Read(actor.actor + actor.healthOffset, &health, sizeof(health)) ||
                    health == actor.deadValue) continue;
            }
            if (actor.deathOffset) {
                uint8_t deathType = 0xff;
                if (!Read(actor.actor + actor.deathOffset, &deathType, sizeof(deathType)) ||
                    deathType != actor.aliveDeathType) continue;
            }
            const auto tr = At<Transform>(component.data(), actor.transformOffset);
            if (!Valid(tr)) continue;
            const double distance = std::sqrt(std::pow(tr.t[0] - camera.location.x, 2) + std::pow(tr.t[1] - camera.location.y, 2) +
                std::pow(tr.t[2] - camera.location.z, 2)) / 100;
            if (!std::isfinite(distance) || distance > maxDistance) continue;
            const auto index = At<uint32_t>(component.data(), actor.indexOffset);
            if (index > 1) continue;
            const auto array = At<Array>(component.data(), actor.arraysOffset + index * sizeof(Array));
            if (array.count != static_cast<int>(actor.boneCount) || array.capacity < array.count || array.capacity > 4096) continue;
            pose.resize(actor.boneCount);
            uint32_t afterIndex = 2;
            if (!Read(array.data, pose.data(), pose.size() * sizeof(Transform)) ||
                !Read(actor.mesh + actor.indexOffset, &afterIndex, sizeof(afterIndex)) || afterIndex != index) continue;
            std::vector<std::array<float, 2>> points(actor.boneCount);
            std::vector<uint8_t> states(actor.boneCount, 0);
            const auto project = [&](uint16_t joint) -> bool {
                if (joint >= actor.boneCount) return false;
                if (!states[joint]) {
                    states[joint] = 1;
                    if (Valid(pose[joint]) && camera.Project(World(tr, {pose[joint].t[0], pose[joint].t[1], pose[joint].t[2]}),
                        points[joint][0], points[joint][1])) states[joint] = 2;
                }
                return states[joint] == 2;
            };
            if (aim && aim->enabled) {
                uint32_t joint = aim->part == 0 ? actor.head : aim->part == 1 ? actor.neck : aim->part == 2 ? actor.chest : actor.pelvis;
                if (joint >= actor.boneCount) joint = actor.aimFallback;
                if (joint < actor.boneCount && project(static_cast<uint16_t>(joint)))
                    ConsiderAim(camera, World(tr, {pose[joint].t[0], pose[joint].t[1], pose[joint].t[2]}), actor.id, *aim, aimResult);
            }
            const auto initialCount = frame.segments.size();
            float left = 2e6f, top = 2e6f, right = -2e6f, bottom = -2e6f;
            for (uint32_t i = 0; i < actor.edgeCount; ++i) {
                const auto& edge = actor.edges[i];
                const bool a = project(edge.parent), b = project(edge.child);
                if (edge.parent < actor.boneCount && a) { left = std::min(left, points[edge.parent][0]); right = std::max(right, points[edge.parent][0]); top = std::min(top, points[edge.parent][1]); bottom = std::max(bottom, points[edge.parent][1]); }
                if (edge.child < actor.boneCount && b) { left = std::min(left, points[edge.child][0]); right = std::max(right, points[edge.child][0]); top = std::min(top, points[edge.child][1]); bottom = std::max(bottom, points[edge.child][1]); }
                if (a && b && edge.draw) frame.segments.push_back({points[edge.parent][0], points[edge.parent][1], points[edge.child][0], points[edge.child][1], static_cast<float>(distance), actor.id | edge.child});
            }
            if (project(actor.head) && project(actor.neck)) {
                const auto a = points[actor.head], b = points[actor.neck];
                const float radius = std::clamp(std::hypot(a[0] - b[0], a[1] - b[1]) * 0.8f, 2.0f, 80.0f);
                frame.segments.push_back({a[0], a[1], radius, radius, static_cast<float>(distance), esp::HeadFlag | actor.id});
            }
            if (right - left > 1 && bottom - top > 1) {
                const float pad = std::max(3.0f, (bottom - top) * 0.06f);
                frame.segments.push_back({left - pad, top - pad, right + pad, bottom + pad, static_cast<float>(distance), esp::BoxFlag | actor.id});
                if (actor.name[0] && frame.names.size() < esp::MaxNames) {
                    esp::NameLabel label{};
                    label.x = (left + right) * 0.5f; label.y = top - 4.0f;
                    label.distance = static_cast<float>(distance); label.actorId = actor.id >> 12;
                    std::memcpy(label.text, actor.name, sizeof(label.text));
                    label.text[sizeof(label.text) - 1] = '\0';
                    frame.names.push_back(label);
                }
                const uint32_t vitalFlags = actor.reserved;
                const bool hasHealth = (vitalFlags & (1u << 20)) != 0;
                const bool hasArmor = (vitalFlags & (1u << 21)) != 0;
                if ((hasHealth || hasArmor) && frame.names.size() < esp::MaxNames * 2) {
                    esp::NameLabel vitals{};
                    vitals.x = hasHealth ? (vitalFlags & 0x7fu) / 100.0f : -1.0f;
                    vitals.y = hasArmor ? ((vitalFlags >> 7) & 0x7fu) / 100.0f : -1.0f;
                    vitals.distance = static_cast<float>(distance);
                    vitals.actorId = esp::VitalsFlag | (((vitalFlags >> 14) & 7u) << 21) |
                        (((vitalFlags >> 17) & 7u) << 18) | (actor.id >> 12);
                    frame.names.push_back(vitals);
                }
            }
            frame.header.actorCount += frame.segments.size() > initialCount;
            if (frame.segments.size() > esp::MaxSegments - MaxEdges - 2) break;
        }
        frame.header.segmentCount = static_cast<uint32_t>(frame.segments.size());
        frame.header.nameCount = static_cast<uint32_t>(frame.names.size());
        return true;
    }
private:
    HANDLE handle = nullptr;
    void* view = nullptr;
    std::vector<Actor> actors;
    std::vector<Transform> pose;
};
}
