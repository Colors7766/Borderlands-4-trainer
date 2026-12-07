#pragma once
#include <windows.h>
#include <filesystem>
#include <fstream>
#include <cstdio>
#include <string>
#include <cmath>
#include <algorithm>
#include <array>
#include <stdexcept>
#include "imgui.h"
#include "protocol.h"

struct EspSettings {
    bool skeleton = true, boxes = true, names = false, levelDisplay = false;
    bool healthBars = true, armorBars = true, showDistance = false;
    bool filterFriendlies = false;
    bool godMode = false, infiniteHealth = false, infiniteArmor = false;
    bool infiniteJump = false, infiniteGlide = false, noSkillCooldown = false;
    bool flightEnabled = false;
    bool infiniteSkillDuration = false, noGrenadeCooldown = false, noToolCooldown = false;
    float moveSpeedScale = 1.0f, playerTimeScale = 1.0f, jumpHeightScale = 1.0f;
    int experienceMultiplier = 1;
    bool infiniteAmmo = false, noReload = false, noSpread = false, noRecoil = false;
    bool guaranteedCritical = false, oneShot = false;
    bool noCharge = false;
    bool magicBullet = false;
    bool magicBulletShowFov = true;
    float magicBulletFov = 8.0f;
    bool maxDropRate = false, maxDropQuality = false;
    float weaponFireRate = 1.0f;
    float projectileSpeedScale = 1.0f;
    float distance = 150.0f;
    bool aimEnabled = false;
    bool aimShowFov = true;
    int aimKey = VK_RBUTTON, aimPart = 0;
    int teleportKey = VK_F6;
    int aimTeleportKey = VK_F7;
    int flightKey = VK_F8;
    float aimDistance = 150.0f, aimFov = 8.0f;
    ImVec4 skeletonColor{0.25f, 1.0f, 0.4f, 1.0f};
    ImVec4 boxColor{1.0f, 0.5f, 0.15f, 1.0f};
    void Save(const std::filesystem::path& path) const {
        std::ofstream file(path, std::ios::trunc);
        file << "skeleton " << skeleton << "\nboxes " << boxes << "\nnames " << names << "\nlevel_display " << levelDisplay
             << "\nhealth_bars " << healthBars << "\narmor_bars " << armorBars << "\nshow_distance " << showDistance
             << "\ndistance " << distance
             << "\nfilter_friendlies " << filterFriendlies
             << "\nskeleton_color " << skeletonColor.x << ' ' << skeletonColor.y << ' ' << skeletonColor.z << ' ' << skeletonColor.w
             << "\nbox_color " << boxColor.x << ' ' << boxColor.y << ' ' << boxColor.z << ' ' << boxColor.w
             << "\naim_enabled " << aimEnabled << "\naim_key " << aimKey << "\naim_part " << aimPart
             << "\nteleport_key " << teleportKey
             << "\naim_teleport_key " << aimTeleportKey
             << "\nflight_enabled " << flightEnabled << "\nflight_key " << flightKey
             << "\naim_distance " << aimDistance << "\naim_fov " << aimFov << "\naim_show_fov " << aimShowFov
             << "\ngod_mode " << godMode << "\ninfinite_health " << infiniteHealth
             << "\ninfinite_armor " << infiniteArmor
             << "\ninfinite_jump " << infiniteJump << "\ninfinite_glide " << infiniteGlide
             << "\nmove_speed_scale " << moveSpeedScale << "\nplayer_time_scale " << playerTimeScale
             << "\njump_height_scale " << jumpHeightScale
             << "\nexperience_multiplier " << experienceMultiplier
             << "\nno_skill_cooldown " << noSkillCooldown
             << "\ninfinite_skill_duration " << infiniteSkillDuration
             << "\nno_grenade_cooldown " << noGrenadeCooldown
             << "\nno_tool_cooldown " << noToolCooldown
             << "\ninfinite_ammo " << infiniteAmmo << "\nno_reload " << noReload
             << "\nno_spread " << noSpread << "\nno_recoil " << noRecoil
             << "\nguaranteed_critical " << guaranteedCritical << "\none_shot " << oneShot
             << "\nno_charge " << noCharge
             << "\nmagic_bullet " << magicBullet << "\nmagic_bullet_fov " << magicBulletFov
             << "\nmagic_bullet_show_fov " << magicBulletShowFov
             << "\nmax_drop_rate " << maxDropRate
             << "\nmax_drop_quality " << maxDropQuality
             << "\nweapon_fire_rate " << weaponFireRate
             << "\nprojectile_speed_scale " << projectileSpeedScale << '\n';
    }
    void Load(const std::filesystem::path& path) {
        std::ifstream file(path);
        std::string name;
        while (file >> name) {
            if (name == "skeleton") file >> skeleton;
            else if (name == "boxes") file >> boxes;
            else if (name == "names") file >> names;
            else if (name == "level_display") file >> levelDisplay;
            else if (name == "health_bars") file >> healthBars;
            else if (name == "armor_bars") file >> armorBars;
            else if (name == "show_distance") file >> showDistance;
            else if (name == "distance") file >> distance;
            else if (name == "filter_friendlies") file >> filterFriendlies;
            else if (name == "aim_enabled") file >> aimEnabled;
            else if (name == "aim_key") file >> aimKey;
            else if (name == "aim_part") file >> aimPart;
            else if (name == "teleport_key") file >> teleportKey;
            else if (name == "aim_teleport_key") file >> aimTeleportKey;
            else if (name == "flight_enabled") file >> flightEnabled;
            else if (name == "flight_key") file >> flightKey;
            else if (name == "aim_distance") file >> aimDistance;
            else if (name == "aim_fov") file >> aimFov;
            else if (name == "aim_show_fov") file >> aimShowFov;
            else if (name == "god_mode") file >> godMode;
            else if (name == "infinite_health") file >> infiniteHealth;
            else if (name == "infinite_armor") file >> infiniteArmor;
            else if (name == "infinite_jump") file >> infiniteJump;
            else if (name == "infinite_glide") file >> infiniteGlide;
            else if (name == "move_speed_scale") file >> moveSpeedScale;
            else if (name == "player_time_scale") file >> playerTimeScale;
            else if (name == "jump_height_scale") file >> jumpHeightScale;
            else if (name == "experience_multiplier") file >> experienceMultiplier;
            else if (name == "no_skill_cooldown") file >> noSkillCooldown;
            else if (name == "infinite_skill_duration") file >> infiniteSkillDuration;
            else if (name == "no_grenade_cooldown") file >> noGrenadeCooldown;
            else if (name == "no_tool_cooldown") file >> noToolCooldown;
            else if (name == "infinite_ammo") file >> infiniteAmmo;
            else if (name == "no_reload") file >> noReload;
            else if (name == "no_spread") file >> noSpread;
            else if (name == "no_recoil") file >> noRecoil;
            else if (name == "guaranteed_critical") file >> guaranteedCritical;
            else if (name == "one_shot") file >> oneShot;
            else if (name == "no_charge") file >> noCharge;
            else if (name == "magic_bullet") file >> magicBullet;
            else if (name == "magic_bullet_fov") file >> magicBulletFov;
            else if (name == "magic_bullet_show_fov") file >> magicBulletShowFov;
            else if (name == "max_drop_rate") file >> maxDropRate;
            else if (name == "max_drop_quality") file >> maxDropQuality;
            else if (name == "weapon_fire_rate") file >> weaponFireRate;
            else if (name == "projectile_speed_scale") file >> projectileSpeedScale;
            else if (name == "skeleton_color") file >> skeletonColor.x >> skeletonColor.y >> skeletonColor.z >> skeletonColor.w;
            else if (name == "box_color") file >> boxColor.x >> boxColor.y >> boxColor.z >> boxColor.w;
            else { std::string unused; std::getline(file, unused); }
        }
        distance = std::isfinite(distance) ? std::clamp(distance, 10.0f, 500.0f) : 150.0f;
        aimDistance = std::isfinite(aimDistance) ? std::clamp(aimDistance, 10.0f, 500.0f) : 150.0f;
        aimFov = std::isfinite(aimFov) ? std::clamp(aimFov, 1.0f, 45.0f) : 8.0f;
        magicBulletFov = std::isfinite(magicBulletFov) ? std::clamp(magicBulletFov, 1.0f, 45.0f) : 8.0f;
        weaponFireRate = std::isfinite(weaponFireRate) ? std::clamp(weaponFireRate, 0.5f, 3.0f) : 1.0f;
        projectileSpeedScale = std::isfinite(projectileSpeedScale) ? std::clamp(projectileSpeedScale, 0.1f, 5.0f) : 1.0f;
        moveSpeedScale = std::isfinite(moveSpeedScale) ? std::clamp(moveSpeedScale, 0.5f, 5.0f) : 1.0f;
        playerTimeScale = std::isfinite(playerTimeScale) ? std::clamp(playerTimeScale, 0.25f, 3.0f) : 1.0f;
        jumpHeightScale = std::isfinite(jumpHeightScale) ? std::clamp(jumpHeightScale, 0.5f, 5.0f) : 1.0f;
        experienceMultiplier = std::clamp(experienceMultiplier, 1, 50);
        aimPart = std::clamp(aimPart, 0, 3);
        if (aimKey < 1 || aimKey > 254 || aimKey == VK_INSERT || aimKey == VK_END) aimKey = VK_RBUTTON;
        if (teleportKey < 1 || teleportKey > 254 || teleportKey == VK_INSERT || teleportKey == VK_END)
            teleportKey = VK_F6;
        if (aimTeleportKey < 1 || aimTeleportKey > 254 || aimTeleportKey == VK_INSERT || aimTeleportKey == VK_END)
            aimTeleportKey = VK_F7;
        if (flightKey < 1 || flightKey > 254 || flightKey == VK_INSERT || flightKey == VK_END)
            flightKey = VK_F8;
        for (ImVec4* color : {&skeletonColor, &boxColor})
            for (float* component : {&color->x, &color->y, &color->z, &color->w})
                *component = std::isfinite(*component) ? std::clamp(*component, 0.0f, 1.0f) : 1.0f;
    }
};

inline bool NeedsTargets(const EspSettings& s) { return s.skeleton || s.boxes || s.names || s.healthBars || s.armorBars || s.showDistance || s.aimEnabled || s.magicBullet; }
inline float TargetDistance(const EspSettings& s) {
    return s.aimEnabled ? std::max(s.distance, s.aimDistance) : s.distance;
}
inline uint32_t PlayerOptionBits(const EspSettings& s) {
    return (s.godMode ? esp::PlayerGodMode : 0u) |
        (s.infiniteHealth ? esp::PlayerInfiniteHealth : 0u) |
        (s.infiniteArmor ? esp::PlayerInfiniteArmor : 0u) |
        (s.infiniteAmmo ? esp::WeaponInfiniteAmmo : 0u) |
        (s.noReload ? esp::WeaponNoReload : 0u) |
        (s.noSpread ? esp::WeaponNoSpread : 0u) |
        (s.noRecoil ? esp::WeaponNoRecoil : 0u) |
        (s.guaranteedCritical ? esp::WeaponGuaranteedCritical : 0u) |
        (s.oneShot ? esp::WeaponOneShot : 0u) |
        (s.magicBullet ? esp::WeaponMagicBullet |
            (static_cast<uint32_t>(std::lround(std::clamp(s.magicBulletFov, 1.0f, 45.0f))) << esp::MagicBulletFovShift) : 0u) |
        (std::abs(s.weaponFireRate - 1.0f) < 0.0001f ? 0u :
            ((static_cast<uint32_t>(std::lround((std::clamp(s.weaponFireRate, 0.5f, 3.0f) - 0.5f) / 2.5f * 254.0f)) + 1u) << 16));
}
inline uint32_t PlayerFeatureBits(const EspSettings& s) {
    return (s.infiniteJump ? esp::PlayerInfiniteJump : 0u) |
        (s.infiniteGlide ? esp::PlayerInfiniteGlide : 0u) |
        (s.noSkillCooldown ? esp::PlayerNoSkillCooldown : 0u) |
        (s.infiniteSkillDuration ? esp::PlayerInfiniteSkillDuration : 0u) |
        (s.noGrenadeCooldown ? esp::PlayerNoGrenadeCooldown : 0u) |
        (s.noToolCooldown ? esp::PlayerNoToolCooldown : 0u) |
        (s.flightEnabled ? esp::PlayerFlight : 0u) |
        (s.noCharge ? esp::WeaponNoCharge : 0u) |
        (static_cast<uint32_t>(std::clamp(s.experienceMultiplier - 1, 0, 49)) << 24) |
        (std::isfinite(s.projectileSpeedScale) && std::abs(s.projectileSpeedScale - 1.0f) >= 0.005f ?
            static_cast<uint32_t>(std::lround(std::clamp(s.projectileSpeedScale, 0.1f, 5.0f) * 100.0f)) << esp::WeaponProjectileSpeedShift : 0u);
}
inline bool& CapturingAimKey() { static bool capturing = false; return capturing; }
inline bool& CapturingTeleportKey() { static bool capturing = false; return capturing; }
inline bool& CapturingAimTeleportKey() { static bool capturing = false; return capturing; }
inline bool& CapturingFlightKey() { static bool capturing = false; return capturing; }
inline RECT* InventoryInputRects() { static RECT rects[2]{}; return rects; }
inline bool* InventoryEditingState() { static bool active[2]{}; return active; }
inline bool IsInventoryInputAtCursor(HWND hwnd) {
    POINT cursor{};
    if (!GetCursorPos(&cursor) || !ScreenToClient(hwnd, &cursor)) return false;
    const RECT* rects = InventoryInputRects();
    for (size_t index = 0; index < 2; ++index)
        if (PtInRect(&rects[index], cursor)) return true;
    return false;
}
inline bool InventoryTextInputActive() {
    const bool* active = InventoryEditingState();
    for (size_t index = 0; index < 2; ++index) if (active[index]) return true;
    return false;
}
inline std::string AimKeyLabel(int key) {
    switch (key) {
    case VK_LBUTTON: return "鼠标左键"; case VK_RBUTTON: return "鼠标右键";
    case VK_MBUTTON: return "鼠标中键"; case VK_XBUTTON1: return "鼠标侧键 1"; case VK_XBUTTON2: return "鼠标侧键 2";
    case VK_MENU: case VK_LMENU: case VK_RMENU: return "Alt";
    case VK_CONTROL: case VK_LCONTROL: case VK_RCONTROL: return "Ctrl";
    case VK_SHIFT: case VK_LSHIFT: case VK_RSHIFT: return "Shift";
    default:
        wchar_t name[64]{};
        const LONG code = static_cast<LONG>(MapVirtualKeyW(key, MAPVK_VK_TO_VSC) << 16);
        if (!GetKeyNameTextW(code, name, 64)) return "按键 " + std::to_string(key);
        char utf8[256]{}; WideCharToMultiByte(CP_UTF8, 0, name, -1, utf8, 256, nullptr, nullptr);
        return utf8;
    }
}

inline void LoadChineseFont() {
    wchar_t windows[MAX_PATH]{};
    GetWindowsDirectoryW(windows, MAX_PATH);
    for (const auto* name : {L"msyh.ttc", L"simhei.ttf", L"simsun.ttc"}) {
        const auto path = std::filesystem::path(windows) / "Fonts" / name;
        if (!std::filesystem::is_regular_file(path)) continue;
        auto* font = ImGui::GetIO().Fonts->AddFontFromFileTTF(
            path.string().c_str(), 18.0f, nullptr,
            ImGui::GetIO().Fonts->GetGlyphRangesChineseSimplifiedCommon());
        if (font) { ImGui::GetIO().FontDefault = font; return; }
    }
    throw std::runtime_error("没有找到可用的中文字体");
}

struct EspUiStatus {
    bool connected = false, fresh = false;
    uint32_t status = esp::Waiting, actors = 0, bones = 0, boxes = 0, heads = 0;
};

// An actual Dear ImGui hue/alpha picker, without English option or preview labels.
inline bool ColorPickerControl(const char* label, ImVec4& color) {
    const std::string popup = std::string(label) + "##拾色器";
    ImGui::PushID(label);
    if (ImGui::ColorButton("##色板", color, ImGuiColorEditFlags_NoTooltip, ImVec2(30, 22)))
        ImGui::OpenPopup(popup.c_str());
    ImGui::SameLine(); ImGui::TextUnformatted(label);
    bool changed = false;
    if (ImGui::BeginPopup(popup.c_str())) {
        ImGui::TextUnformatted(label);
        ImGui::SetNextItemWidth(240);
        changed = ImGui::ColorPicker4("##颜色", &color.x,
            ImGuiColorEditFlags_NoInputs | ImGuiColorEditFlags_NoOptions | ImGuiColorEditFlags_NoSidePreview |
            ImGuiColorEditFlags_NoLabel | ImGuiColorEditFlags_NoTooltip | ImGuiColorEditFlags_AlphaBar |
            ImGuiColorEditFlags_PickerHueBar | ImGuiColorEditFlags_DisplayRGB);
        ImGui::EndPopup();
    }
    ImGui::PopID();
    return changed;
}

inline bool DrawEspMenu(bool& open, EspSettings& settings, const EspUiStatus& status, void* mapping = nullptr,
                        bool dropRateAvailable = true, bool dropQualityAvailable = true) {
    bool changed = false;
    static uint32_t currencyAddAmounts[2]{};
    bool* inventoryEditing = InventoryEditingState();
    static uint32_t inventorySequence = 0;
    ImGui::SetNextWindowSize(ImVec2(450, 0), ImGuiCond_FirstUseEver);
    if (ImGui::Begin("无主之地4菜单", &open, ImGuiWindowFlags_AlwaysAutoResize)) {
        if (ImGui::BeginTabBar("功能分页")) {
            if (ImGui::BeginTabItem("透视")) {
                ImGui::Spacing();
                changed |= ImGui::Checkbox("骨骼透视", &settings.skeleton);
                ImGui::SameLine(220);
                changed |= ColorPickerControl("骨骼颜色", settings.skeletonColor);
                changed |= ImGui::Checkbox("方框透视", &settings.boxes);
                ImGui::SameLine(220);
                changed |= ColorPickerControl("方框颜色", settings.boxColor);
                changed |= ImGui::Checkbox("名称透视", &settings.names);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("等级显示", &settings.levelDisplay);
                changed |= ImGui::Checkbox("显示血量", &settings.healthBars);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("显示护甲", &settings.armorBars);
                changed |= ImGui::Checkbox("显示距离", &settings.showDistance);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("过滤友军", &settings.filterFriendlies);
                ImGui::SetNextItemWidth(280);
                changed |= ImGui::SliderFloat("透视距离", &settings.distance, 10.0f, 500.0f, "%.0f 米");
                ImGui::Spacing(); ImGui::Separator();
                if (!status.connected) ImGui::TextColored(ImVec4(1, 0.65f, 0.3f, 1), "等待游戏内读取插件连接");
                else if (!status.fresh) ImGui::TextUnformatted("已连接，等待新的游戏数据");
                else if (status.status == esp::Error) ImGui::TextUnformatted("读取插件报告错误，详情见 SDK 控制台");
                else if (status.status == esp::Waiting) ImGui::TextUnformatted("等待进入存档");
                else if (status.status == esp::Disabled) ImGui::TextUnformatted("读取已暂停");
                else ImGui::Text("目标：%u    骨骼线：%u    方框：%u", status.actors, status.bones, status.boxes);
                ImGui::TextUnformatted("Insert 菜单    End 卸载");
                ImGui::EndTabItem();
            }
            if (ImGui::BeginTabItem("自瞄")) {
                ImGui::Spacing();
                changed |= ImGui::Checkbox("自瞄开关", &settings.aimEnabled);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("显示自瞄 FOV", &settings.aimShowFov);
                ImGui::TextUnformatted("自瞄热键"); ImGui::SameLine();
                auto& capturing = CapturingAimKey();
                static bool released = false;
                const auto label = capturing ? std::string("请先松开按键，再按新热键") : AimKeyLabel(settings.aimKey);
                if (ImGui::Button(label.c_str(), ImVec2(280, 0))) { capturing = true; released = false; }
                if (capturing) {
                    int held = 0;
                    for (int key = 1; key < 255; ++key) if (GetAsyncKeyState(key) & 0x8000) { held = key; break; }
                    if (!held) released = true;
                    else if (released && held == VK_ESCAPE) capturing = false;
                    else if (released && held != VK_INSERT && held != VK_END) {
                        settings.aimKey = held; capturing = false; changed = true;
                    }
                }
                ImGui::SetNextItemWidth(280);
                changed |= ImGui::SliderFloat("自瞄距离", &settings.aimDistance, 10.0f, 500.0f, "%.0f 米");
                ImGui::SetNextItemWidth(280);
                changed |= ImGui::SliderFloat("自瞄 FOV", &settings.aimFov, 1.0f, 45.0f, "%.1f 度");
                ImGui::SetNextItemWidth(280);
                changed |= ImGui::Combo("自瞄部位", &settings.aimPart, "头部\0颈部\0胸部\0骨盆\0");
                ImGui::Spacing();
                changed |= ImGui::Checkbox("魔法子弹", &settings.magicBullet);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("显示魔法子弹 FOV", &settings.magicBulletShowFov);
                ImGui::SetNextItemWidth(280);
                changed |= ImGui::SliderFloat("魔法子弹 FOV", &settings.magicBulletFov, 1.0f, 45.0f, "%.0f 度");
                ImGui::EndTabItem();
            }
            if (ImGui::BeginTabItem("玩家")) {
                ImGui::Spacing();
                changed |= ImGui::Checkbox("无敌", &settings.godMode);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("无限生命", &settings.infiniteHealth);
                changed |= ImGui::Checkbox("无限护甲", &settings.infiniteArmor);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("无限跳跃", &settings.infiniteJump);
                changed |= ImGui::Checkbox("无限滑翔", &settings.infiniteGlide);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("技能无冷却", &settings.noSkillCooldown);
                changed |= ImGui::Checkbox("无限技能持续时间", &settings.infiniteSkillDuration);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("工具无冷却", &settings.noToolCooldown);
                changed |= ImGui::Checkbox("手雷无冷却", &settings.noGrenadeCooldown);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("飞天", &settings.flightEnabled);
                ImGui::SameLine();
                auto& flightCapturing = CapturingFlightKey();
                static bool flightReleased = false;
                const auto flightLabel = flightCapturing ? std::string("按新热键") : AimKeyLabel(settings.flightKey);
                if (ImGui::Button((flightLabel + "##flight_key").c_str(), ImVec2(80, 0))) {
                    flightCapturing = true; flightReleased = false;
                }
                if (flightCapturing) {
                    int held = 0;
                    for (int key = 1; key < 255; ++key) if (GetAsyncKeyState(key) & 0x8000) { held = key; break; }
                    if (!held) flightReleased = true;
                    else if (flightReleased && held == VK_ESCAPE) flightCapturing = false;
                    else if (flightReleased && held != VK_INSERT && held != VK_END) {
                        settings.flightKey = held; flightCapturing = false; changed = true;
                    }
                }
                ImGui::TextUnformatted("传送到标记点"); ImGui::SameLine();
                auto& teleportCapturing = CapturingTeleportKey();
                static bool teleportReleased = false;
                const auto teleportLabel = teleportCapturing ? std::string("按新热键") : AimKeyLabel(settings.teleportKey);
                if (ImGui::Button(teleportLabel.c_str(), ImVec2(80, 0))) {
                    teleportCapturing = true; teleportReleased = false;
                }
                if (teleportCapturing) {
                    int held = 0;
                    for (int key = 1; key < 255; ++key) if (GetAsyncKeyState(key) & 0x8000) { held = key; break; }
                    if (!held) teleportReleased = true;
                    else if (teleportReleased && held == VK_ESCAPE) teleportCapturing = false;
                    else if (teleportReleased && held != VK_INSERT && held != VK_END) {
                        settings.teleportKey = held; teleportCapturing = false; changed = true;
                    }
                }
                ImGui::SameLine(202);
                ImGui::TextUnformatted("传送到瞄准位置"); ImGui::SameLine();
                auto& aimTeleportCapturing = CapturingAimTeleportKey();
                static bool aimTeleportReleased = false;
                const auto aimTeleportLabel = aimTeleportCapturing ? std::string("按新热键") : AimKeyLabel(settings.aimTeleportKey);
                if (ImGui::Button(aimTeleportLabel.c_str(), ImVec2(80, 0))) {
                    aimTeleportCapturing = true; aimTeleportReleased = false;
                }
                if (aimTeleportCapturing) {
                    int held = 0;
                    for (int key = 1; key < 255; ++key) if (GetAsyncKeyState(key) & 0x8000) { held = key; break; }
                    if (!held) aimTeleportReleased = true;
                    else if (aimTeleportReleased && held == VK_ESCAPE) aimTeleportCapturing = false;
                    else if (aimTeleportReleased && held != VK_INSERT && held != VK_END) {
                        settings.aimTeleportKey = held; aimTeleportCapturing = false; changed = true;
                    }
                }
                ImGui::SetNextItemWidth(180);
                changed |= ImGui::SliderFloat("移速", &settings.moveSpeedScale, 0.5f, 5.0f, "%.2f 倍");
                ImGui::SameLine(220);
                ImGui::SetNextItemWidth(180);
                changed |= ImGui::SliderFloat("玩家速度", &settings.playerTimeScale, 0.25f, 3.0f, "%.2f 倍");
                ImGui::SetNextItemWidth(180);
                changed |= ImGui::SliderFloat("跳跃高度", &settings.jumpHeightScale, 0.5f, 5.0f, "%.2f 倍");
                ImGui::SetNextItemWidth(180);
                changed |= ImGui::SliderInt("经验倍率", &settings.experienceMultiplier, 1, 50, "%d 倍");
                ImGui::EndTabItem();
            }
            if (ImGui::BeginTabItem("武器")) {
                ImGui::Spacing();
                changed |= ImGui::Checkbox("无限弹药", &settings.infiniteAmmo);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("无需换弹", &settings.noReload);
                changed |= ImGui::Checkbox("无扩散", &settings.noSpread);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("无后座", &settings.noRecoil);
                changed |= ImGui::Checkbox("必定暴击", &settings.guaranteedCritical);
                ImGui::SameLine(220);
                changed |= ImGui::Checkbox("一击必杀", &settings.oneShot);
                changed |= ImGui::Checkbox("无需蓄力", &settings.noCharge);
                ImGui::SetNextItemWidth(280);
                changed |= ImGui::SliderFloat("武器射速", &settings.weaponFireRate, 0.5f, 3.0f, "%.2f 倍");
                ImGui::SetNextItemWidth(280);
                changed |= ImGui::SliderFloat("子弹飞行速度", &settings.projectileSpeedScale, 0.1f, 5.0f, "%.2f 倍");
                ImGui::EndTabItem();
            }
            if (ImGui::BeginTabItem("库存")) {
                ImGui::BeginDisabled(!dropRateAvailable);
                changed |= ImGui::Checkbox("最高掉落率", &settings.maxDropRate);
                ImGui::EndDisabled();
                if (!dropRateAvailable)
                    ImGui::TextDisabled("当前游戏版本未匹配掉落率特征");
                ImGui::SameLine(220);
                ImGui::BeginDisabled(!dropQualityAvailable);
                changed |= ImGui::Checkbox("最高掉落品质", &settings.maxDropQuality);
                ImGui::EndDisabled();
                if (!dropQualityAvailable)
                    ImGui::TextDisabled("当前游戏版本未匹配品质特征");
                uint64_t currentValues[2]{};
                uint32_t responseSequence = inventorySequence, responseStatus = 0;
                if (esp::ReadInventoryState(mapping, currentValues, responseSequence, responseStatus) &&
                    responseSequence != inventorySequence) {
                    inventorySequence = responseSequence;
                }
                auto currencyControl = [&](size_t index, const char* inputId, const char* buttonLabel,
                                           float secondColumn) {
                    if (secondColumn > 0) ImGui::SameLine(secondColumn);
                    ImGui::SetNextItemWidth(88);
                    ImGui::InputScalar(inputId, ImGuiDataType_U32, &currencyAddAmounts[index]);
                    const ImVec2 inputMin = ImGui::GetItemRectMin();
                    const ImVec2 inputMax = ImGui::GetItemRectMax();
                    InventoryInputRects()[index] = {static_cast<LONG>(std::floor(inputMin.x)),
                        static_cast<LONG>(std::floor(inputMin.y)), static_cast<LONG>(std::ceil(inputMax.x)),
                        static_cast<LONG>(std::ceil(inputMax.y))};
                    inventoryEditing[index] = ImGui::IsItemActive();
                    ImGui::SameLine();
                    ImGui::BeginDisabled(!(responseStatus & (1u << index)) || !mapping);
                    if (ImGui::Button(buttonLabel, ImVec2(88, 0)))
                        esp::WriteCurrencyAddRequest(mapping, static_cast<uint32_t>(index), currencyAddAmounts[index]);
                    ImGui::EndDisabled();
                };
                currencyControl(0, "##现金增加量", "添加现金", 0);
                currencyControl(1, "##镒矿增加量", "添加镒矿", 210);
                ImGui::EndTabItem();
            }
            ImGui::EndTabBar();
        }
    }
    ImGui::End();
    return changed;
}

inline float AimFovRadius(float width, float horizontalFov, float aimFov) {
    constexpr float radians = 3.14159265358979323846f / 180.0f;
    if (!std::isfinite(horizontalFov) || horizontalFov < 5 || horizontalFov > 175) horizontalFov = 90;
    return width * 0.5f * std::tan(aimFov * radians) / std::tan(horizontalFov * radians * 0.5f);
}

inline EspUiStatus DrawEspFrame(const esp::Snapshot& frame, EspSettings& settings, bool connected, bool fresh) {
    EspUiStatus status;
    status.connected = connected; status.fresh = fresh;
    if (settings.aimEnabled && settings.aimShowFov) {
        const float cameraFov = frame.header.cameraFov;
        const auto display = ImGui::GetIO().DisplaySize;
        const float radius = AimFovRadius(display.x, cameraFov, settings.aimFov);
        if (std::isfinite(radius) && radius > 0)
            ImGui::GetBackgroundDrawList()->AddCircle(ImVec2(display.x * 0.5f, display.y * 0.5f), radius,
                IM_COL32(240, 240, 240, 210), 128, 1.0f);
    }
    if (settings.magicBullet && settings.magicBulletShowFov) {
        const auto display = ImGui::GetIO().DisplaySize;
        const float radius = AimFovRadius(display.x, frame.header.cameraFov, std::round(settings.magicBulletFov));
        if (std::isfinite(radius) && radius > 0)
            ImGui::GetBackgroundDrawList()->AddCircle(ImVec2(display.x * 0.5f, display.y * 0.5f), radius,
                IM_COL32(110, 190, 255, 210), 128, 1.0f);
    }
    if (!fresh) return status;
    status.status = frame.header.status;
    status.actors = frame.header.actorCount;
    if (status.status != esp::Active || !frame.header.width || !frame.header.height) return status;
    const auto size = ImGui::GetIO().DisplaySize;
    const float sx = size.x / frame.header.width, sy = size.y / frame.header.height;
    auto* draw = ImGui::GetBackgroundDrawList();
    draw->PushClipRect(ImVec2(0, 0), size, true);
    const auto vitalColor = [](uint32_t type) {
        switch (type & 7u) {
        case 0: return IM_COL32(238, 24, 48, 255);
        case 1: return IM_COL32(0, 211, 250, 255);
        case 2: return IM_COL32(242, 194, 13, 255);
        case 3: return IM_COL32(150, 150, 150, 255);
        case 4: return IM_COL32(240, 240, 240, 255);
        case 5: return IM_COL32(175, 90, 220, 255);
        case 6: return IM_COL32(24, 199, 183, 255);
        default: return IM_COL32(214, 169, 0, 255);
        }
    };
    const auto drawVital = [&](float x, float y, float ratio, ImU32 color, float width, float height) {
        const float barWidth = width;
        draw->AddRectFilled(ImVec2(x, y), ImVec2(x + barWidth, y + height), IM_COL32(10, 12, 16, 220));
        if (std::isfinite(ratio) && ratio >= 0.0f) {
            ratio = std::clamp(ratio, 0.0f, 1.0f);
            if (ratio > 0.0f)
                draw->AddRectFilled(ImVec2(x, y + height * (1.0f - ratio)), ImVec2(x + barWidth, y + height), color);
        }
    };
    if (settings.healthBars || settings.armorBars) {
        for (const auto& item : frame.segments) {
            if (!(item.flags & esp::BoxFlag) || item.distance > settings.distance) continue;
            const uint32_t actorId = (item.flags & ~(esp::BoxFlag | esp::HeadFlag)) >> 12;
            const esp::NameLabel* vitals = nullptr;
            for (const auto& label : frame.names)
                if ((label.actorId & esp::VitalsFlag) && (label.actorId & 0x3ffffu) == actorId) {
                    vitals = &label;
                    break;
                }
            if (!vitals) continue;
            const bool hasArmor = vitals->y >= 0.0f;
            const bool showArmor = settings.armorBars && hasArmor;
            const bool showHealth = settings.healthBars && vitals->x >= 0.0f;
            const float boxTop = std::min(item.y1, item.y2) * sy;
            const float boxBottom = std::max(item.y1, item.y2) * sy;
            const float boxHeight = boxBottom - boxTop;
            if (!std::isfinite(boxHeight) || boxHeight <= 1.0f) continue;
            const float height = boxHeight * 0.9f;
            const float width = std::clamp(boxHeight * 0.06f, 1.0f, 6.0f);
            const float gap = std::clamp(boxHeight * 0.02f, 1.0f, 4.0f);
            const float y = boxTop + (boxHeight - height) * 0.5f;
            const float x = std::max(item.x1, item.x2) * sx + gap;
            const uint32_t healthColor = (vitals->actorId >> 21) & 7u;
            const uint32_t armorColor = (vitals->actorId >> 18) & 7u;
            float barX = x;
            if (showArmor) {
                drawVital(barX, y, vitals->y, vitalColor(armorColor), width, height);
                barX += width + gap;
            }
            if (showHealth) {
                drawVital(barX, y, vitals->x, vitalColor(healthColor), width, height);
            }
        }
    }
    if (settings.showDistance) {
        for (const auto& item : frame.segments) {
            if (!(item.flags & esp::BoxFlag) || item.distance > settings.distance || !std::isfinite(item.distance)) continue;
            const float left = std::min(item.x1, item.x2) * sx;
            const float bottom = std::max(item.y1, item.y2) * sy;
            if (left < 0 || left > size.x || bottom < 0 || bottom > size.y) continue;
            char distanceText[32]{};
            std::snprintf(distanceText, sizeof(distanceText), "%.0f 米", item.distance);
            const ImVec2 textSize = ImGui::CalcTextSize(distanceText);
            const ImVec2 pos(left, std::min(bottom + 2.0f, size.y - textSize.y));
            draw->AddRectFilled(ImVec2(pos.x - 2.0f, pos.y - 1.0f),
                ImVec2(pos.x + textSize.x + 2.0f, pos.y + textSize.y + 1.0f), IM_COL32(0, 0, 0, 165), 2.0f);
            draw->AddText(pos, IM_COL32(255, 245, 215, 255), distanceText);
        }
    }
    if (settings.names) {
        for (const auto& name : frame.names) {
            if (name.actorId & esp::VitalsFlag) continue;
            if (name.distance > settings.distance) continue;
            ImVec2 anchor(name.x * sx, name.y * sy);
            for (const auto& box : frame.segments) {
                if ((box.flags & esp::BoxFlag) &&
                    ((box.flags & ~(esp::BoxFlag | esp::HeadFlag)) >> 12) == name.actorId) {
                    anchor.x = (box.x1 + box.x2) * 0.5f * sx;
                    anchor.y = std::min(box.y1, box.y2) * sy;
                    break;
                }
            }
            if (anchor.x < 0 || anchor.x > size.x || anchor.y < 0 || anchor.y > size.y) continue;
            const char* labelText = name.text;
            char combinedLabel[sizeof(name.text)]{};
            if (!settings.levelDisplay) {
                if (const char* separator = std::strchr(labelText, '\x1f'))
                    labelText = separator + 1;
            } else if (const char* separator = std::strchr(labelText, '\x1f')) {
                std::memcpy(combinedLabel, labelText, sizeof(combinedLabel) - 1);
                combinedLabel[sizeof(combinedLabel) - 1] = '\0';
                combinedLabel[separator - labelText] = ' ';
                labelText = combinedLabel;
            }
            if (!*labelText) continue;
            const ImVec2 textSize = ImGui::CalcTextSize(labelText);
            const ImVec2 pos(anchor.x - textSize.x * 0.5f, anchor.y - textSize.y - 8.0f);
            draw->AddRectFilled(ImVec2(pos.x - 4, pos.y - 2),
                ImVec2(pos.x + textSize.x + 4, pos.y + textSize.y + 2), IM_COL32(0, 0, 0, 165), 2.0f);
            draw->AddText(pos, IM_COL32(255, 245, 215, 255), labelText);
        }
    }
    for (const auto& item : frame.segments) {
        if (item.distance > settings.distance) continue;
        const ImVec2 a(item.x1 * sx, item.y1 * sy), b(item.x2 * sx, item.y2 * sy);
        if (item.flags & esp::HeadFlag) {
            const float radius = item.x2 * std::min(sx, sy);
            if (settings.skeleton && radius > 0 && a.x + radius >= 0 && a.y + radius >= 0 &&
                a.x - radius <= size.x && a.y - radius <= size.y) {
                draw->AddCircle(a, radius, ImGui::ColorConvertFloat4ToU32(settings.skeletonColor), 24, 1.5f);
                ++status.heads;
            }
            continue;
        }
        if (std::max(a.x, b.x) < 0 || std::min(a.x, b.x) > size.x || std::max(a.y, b.y) < 0 || std::min(a.y, b.y) > size.y) continue;
        if (item.flags & esp::BoxFlag) {
            if (settings.boxes) { draw->AddRect(a, b, ImGui::ColorConvertFloat4ToU32(settings.boxColor), 0, 0, 1.5f); ++status.boxes; }
        } else if (settings.skeleton) {
            draw->AddLine(a, b, ImGui::ColorConvertFloat4ToU32(settings.skeletonColor), 1.5f); ++status.bones;
        }
    }
    draw->PopClipRect();
    return status;
}
