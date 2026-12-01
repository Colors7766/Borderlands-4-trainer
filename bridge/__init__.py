"""BL4 real-bone producer. Engine calls run only inside game-thread hooks."""
from __future__ import annotations

import atexit
import ctypes
import math
import mmap
import os
import re
from pathlib import Path
import struct
import sys
import time
from types import ModuleType
import traceback

import unrealsdk
from unrealsdk.hooks import Type, add_hook, has_hook, remove_hook
from unrealsdk.unreal import WeakPointer
from mods_base import Game, build_mod, get_pc

MAGIC = 0x34505342
CONFIG_MAGIC = 0x43455342
VERSION = 6
SHUTDOWN_REQUEST = 0x80000000
SHUTDOWN_ACK = 0x40000000
PLAYER_GODMODE = 0x1
PLAYER_INFINITE_HEALTH = 0x2
PLAYER_INFINITE_ARMOR = 0x4
PLAYER_OPTION_MASK = 0x00ffffff
TELEPORT_REQUEST = 0x02000000
AIM_TELEPORT_REQUEST = 0x04000000
BOX_FLAG = 0x80000000
HEAD_FLAG = 0x40000000
DEFAULT_UPDATE_HZ = 30.0
NATIVE_BACKEND = True
MAX_SEGMENTS = 8192
HEADER = struct.Struct("<6IQ6I256s")
SEGMENT = struct.Struct("<5fI")
NAME_LABEL = struct.Struct("<3fI64s")
CONFIG = struct.Struct("<4IfIfI32x")
NAMES_OFFSET = HEADER.size + MAX_SEGMENTS * SEGMENT.size
CONFIG_OFFSET = NAMES_OFFSET + 64 * NAME_LABEL.size
PLAYER_SETTINGS = struct.Struct("<I3f")
PLAYER_SETTINGS_OFFSET = CONFIG_OFFSET + CONFIG.size
INVENTORY_TRANSFER = struct.Struct("<IIQII2Q")
INVENTORY_OFFSET = PLAYER_SETTINGS_OFFSET + PLAYER_SETTINGS.size
MAPPING_SIZE = INVENTORY_OFFSET + INVENTORY_TRANSFER.size
ROOT = Path(__file__).resolve().parents[2] / "BorderlandsESP"
BRIDGE_SOURCES = globals().get("BRIDGE_SOURCES", {})
HOOK_PATHS = (
    "/Script/Engine.HUD:ReceiveDrawHUD",
    "/Script/Engine.CameraModifier:BlueprintModifyCamera",
)


def log(message: str) -> None:
    print("[BorderlandsESP] " + message)


def out_value(result):
    """A void UFunction with one out parameter returns (Ellipsis, out)."""
    if not isinstance(result, tuple) or len(result) != 2:
        raise TypeError("Unexpected SDK out-parameter result: " + repr(result))
    return result[1]


def load_bridge_module(name, filename):
    source = BRIDGE_SOURCES.get(filename)
    if source is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location(name, ROOT / "bridge" / filename)
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot load bridge module {filename}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(name, None)
            raise
        return module
    module = ModuleType(name)
    module.__file__ = str(ROOT / "bridge" / filename)
    sys.modules[name] = module
    try:
        exec(compile(source, module.__file__, "exec"), module.__dict__)
    except Exception:
        sys.modules.pop(name, None)
        raise
    return module


def xyz(vector):
    return float(vector.X), float(vector.Y), float(vector.Z)


def same_object(left, right):
    return left is not None and right is not None and left._get_address() == right._get_address()


def enum_values(enum_type):
    members = getattr(enum_type, '__members__', {}) if enum_type is not None else {}
    if not members and enum_type is not None:
        as_python_enum = getattr(enum_type, '_as_py', None)
        if as_python_enum is not None:
            try:
                members = getattr(as_python_enum(), '__members__', {})
            except Exception:
                members = {}
    return {str(name).rsplit('.', 1)[-1].lower(): int(value) for name, value in members.items()}


def health_layout(actor_class):
    prop = actor_class._find_prop('HealthCondition')
    values = enum_values(getattr(prop, 'Enum', None))
    if type(prop).__name__ != 'ZEnumProperty' or int(prop.ElementSize) != 1 or 'dead' not in values:
        raise ValueError('Unrecognized HealthCondition enum')
    try:
        death_prop = actor_class._find_prop('DeathType')
        death_values = enum_values(getattr(death_prop, 'Enum', None))
        if type(death_prop).__name__ != 'ZEnumProperty' or int(death_prop.ElementSize) != 1 or 'none' not in death_values:
            death_prop = None
            death_none = 0xff
        else:
            death_none = death_values['none']
    except Exception:
        death_prop, death_none = None, 0xff
    return prop, values['dead'], death_prop, death_none

def body_edges(names, parents, force_non_humanoid=False):
    """Select anatomical branches, retaining each rig's actual parent hierarchy."""
    lookup = {name: i for i, name in enumerate(names)}
    parent_ids = [lookup.get(parent) for parent in parents]
    compact = [re.sub(r"[^a-z0-9]", "", name.lower()) for name in names]

    quadruped = all(f'{side}{end}foot' in compact
                    for side in ('l', 'r') for end in ('front', 'back'))
    if force_non_humanoid or quadruped:
        # Match complete bone roles from the captured Beast rig. Substring
        # matching mistakes Hammerhead_Trunk for Head and Footstep for Foot.
        # Root, Chest, toes and all variant attachments are not body joints.
        selected = {index for index, name in enumerate(compact) if
                    re.fullmatch(r'(?:hips?|pelvis|spine\d*|neck\d*|head\d*|tail\d*)', name) or
                    re.fullmatch(r'[lr](?:front|back|fore|hind|rear)(?:clav|hip|thigh|shin|calf|ankle|foot|paw|hoof)\d*', name)}
        # Preserve only actual parent-child links, never reconnect through a
        # discarded attachment, IK or helper branch.
        return [(parent_ids[child], child) for child in sorted(selected)
                if parent_ids[child] in selected]

    helpers = ("camera", "weapon", "backarm", "jawline", "necksupport", "footstep", "kneepole", "polevector", "toroot",
               "twist", "aux", "shield", "cape", "skirt", "tassle", "tassel",
               "backpack", "cloth", "hair", "socket", "attach", "object", "control",
               "thumb", "index", "middle", "ring", "pinky", "finger", "eyelid",
               "eyebrow", "eyeball", "teeth", "tongue", "lip", "muzzle", "face", "jaw", "chin",
               "chest", "thorax", "fx", "armor", "boil", "tentacle", "wing", "antenna",
               "fin", "beastmode", "corrector", "phasecat", "cartilage", "neckfat", "plate",
               "ltail", "rtail", "aquatail")
    excluded = {i for i, name in enumerate(compact)
                if any(part in name for part in helpers) or "ik" in name or name.startswith("vb")}
    # Control branches may contain names such as L_Elbow: never reconnect these
    # to the torso just because the control parent itself was removed.
    branch_roots = {i for i, name in enumerate(compact)
                    if any(part in name for part in ("camera", "weapon", "backarm", "jawline", "necksupport", "toroot", "kneepole", "control", "face", "jaw", "chin", "chest", "thorax",
                                                     "armor", "boil", "tentacle", "wing", "antenna", "fin", "beastmode", "corrector", "phasecat", "cartilage", "neckfat", "plate",
                                                     "ltail", "rtail", "aquatail"))
                    or "ik" in name or name.startswith("vb")}
    for index in range(len(names)):
        ancestor = parent_ids[index]
        visited = {index}
        while ancestor is not None and ancestor not in visited:
            if ancestor in branch_roots:
                excluded.add(index)
                break
            visited.add(ancestor)
            ancestor = parent_ids[ancestor]
    anatomy = ("hip", "pelvis", "spine", "neck", "head", "clav", "shoulder", "chest",
               "abdomen", "thorax", "body", "waist", "arm", "hand", "thigh", "calf",
               "shin", "foot", "toe", "tail", "leg", "paw", "hoof", "knee", "elbow", "wrist", "ankle")
    anatomical = {i for i, name in enumerate(compact)
                  if i not in excluded and any(part in name for part in anatomy)}
    # Recognized anatomy keeps the torso and limb branches; unknown naming still
    # falls back to the cleaned native hierarchy.
    selected = anatomical if len(anatomical) >= 2 else set(range(len(names))) - excluded
    has_pelvis = any(name in ("hips", "hip", "pelvis", "spinebase") for name in compact)
    for index in tuple(selected):
        ancestor = parent_ids[index]
        visited = {index}
        while ancestor is not None and ancestor not in visited:
            if ancestor in branch_roots:
                break
            if has_pelvis and compact[ancestor] == "root":
                break
            if ancestor not in excluded:
                selected.add(ancestor)
            visited.add(ancestor)
            ancestor = parent_ids[ancestor]
    edges = []
    for child in sorted(selected):
        ancestor = parent_ids[child]
        visited = {child}
        while ancestor is not None and ancestor not in visited:
            if ancestor in selected:
                edges.append((ancestor, child))
                break
            visited.add(ancestor)
            ancestor = parent_ids[ancestor]
    return edges


class Bridge:
    def __init__(self):
        self.mapping = None
        self.native = None
        self.aim = None
        self.player_protection = None
        self.inventory_request_sequence = 0
        self.last_inventory_refresh = 0.0
        self.inventory_log_tokens = set()
        self.sequence = 0
        self.next_tick = 0.0
        self.tick_rate = 0.0
        self.last_scan = 0.0
        self.last_error = 0.0
        self.last_alive_log = 0.0
        self.records = []
        self.topology_cache = {}
        self.health_layouts = {}
        self.dead_actors_filtered = 0
        self.actor_ids = {}
        self.next_actor_id = 0
        self.pawn_ref = WeakPointer()
        self.statics = None
        self.pawn_class = None
        self.mesh_class = None
        self.screen_location = None
        self.name_library = None
        self.character_names = None
        self.balance_library = None
        self.damage_statics = None
        self.oak_boss_statics = None
        self.text_library = None
        self.internationalization = None
        self.logged_display_names = set()
        self.logged_enemy_levels = set()
        self.logged_health_types = set()
        self.logged_name_errors = set()
        self.name_labels = []
        self.hooks = []
        self.in_tick = False
        self.received_tick = False
        self.stopping = False
        self.clock = ctypes.windll.kernel32.GetTickCount64
        self.clock.argtypes = []
        self.clock.restype = ctypes.c_ulonglong

    def start(self):
        if self.mapping is not None:
            return
        self.stopping = False
        self.next_tick = self.tick_rate = self.last_scan = 0.0
        atexit.unregister(self.stop)
        atexit.register(self.stop)
        self.mapping = mmap.mmap(-1, MAPPING_SIZE, tagname=f"Local\\BL4BorderlandsESP_{os.getpid()}")
        self.mapping[CONFIG_OFFSET:PLAYER_SETTINGS_OFFSET] = CONFIG.pack(
            CONFIG_MAGIC, VERSION, 0, 1, 150.0, 64, DEFAULT_UPDATE_HZ, 0)
        PLAYER_SETTINGS.pack_into(self.mapping, PLAYER_SETTINGS_OFFSET, 0, 1.0, 1.0, 1.0)
        INVENTORY_TRANSFER.pack_into(self.mapping, INVENTORY_OFFSET, *([0] * 7))
        self.publish(0, 0, (), 0, 1, "Waiting for a loaded character")
        if NATIVE_BACKEND:
            module = load_bridge_module('bl4_native_registry', 'native_registry.py')
            self.native = module.NativeRegistry(ROOT, log)
            aim_module = load_bridge_module('bl4_aim_control', 'aim_control.py')
            self.aim = aim_module.AimControl(self.mapping, unrealsdk, get_pc, self.clock, log)
        player_module = load_bridge_module('bl4_player_protection', 'player_protection.py')
        self.player_protection = player_module.PlayerProtection(get_pc, log)
        for index, path in enumerate(HOOK_PATHS):
            identifier = f"bl4_borderlands_esp_tick_{index}"
            try:
                remove_hook(path, Type.POST_UNCONDITIONAL, identifier)
                result = add_hook(path, Type.POST_UNCONDITIONAL, identifier, self.tick)
                present = has_hook(path, Type.POST_UNCONDITIONAL, identifier)
                self.hooks.append((path, identifier))
                log(f"Hook registration: {path}; add_result={result!r}; has_hook={present!r}")
            except Exception:
                log("Hook unavailable: " + path + "\n" + traceback.format_exc())
        if not self.hooks:
            self.publish(0, 0, (), 0, 3, "No game-thread hook registered; see SDK console")
        log(f"Bridge started; pid={os.getpid()}, protocol={VERSION}, mapping={MAPPING_SIZE} bytes")

    def stop(self, acknowledge=False):
        self.stopping = True
        # Retain failed registrations for a retry. Never acknowledge partial cleanup.
        remaining = []
        for path, identifier in self.hooks:
            try:
                remove_hook(path, Type.POST_UNCONDITIONAL, identifier)
                if has_hook(path, Type.POST_UNCONDITIONAL, identifier):
                    raise RuntimeError("SDK still reports hook after removal")
            except Exception:
                remaining.append((path, identifier))
                log("Hook removal failed: " + path + "\n" + traceback.format_exc())
        self.hooks = remaining
        self.records.clear()
        self.topology_cache.clear()
        self.health_layouts.clear()
        self.actor_ids.clear()
        self.pawn_ref = WeakPointer()
        self.statics = self.pawn_class = self.mesh_class = None
        self.screen_location = None
        if remaining:
            return False
        atexit.unregister(self.stop)
        if self.player_protection is not None:
            self.player_protection.close()
            self.player_protection = None
        self.aim = None
        if self.native is not None:
            self.native.close()
            self.native = None
        if self.mapping is not None:
            self.publish(0, 0, (), 0, 4, "Bridge unloaded")
            if acknowledge:
                values = list(CONFIG.unpack_from(self.mapping, CONFIG_OFFSET))
                sequence = (values[2] + 2) & 0xFFFFFFFE
                struct.pack_into("<I", self.mapping, CONFIG_OFFSET + 8, sequence | 1)
                values[2], values[3], values[7] = sequence | 1, 0, SHUTDOWN_ACK
                CONFIG.pack_into(self.mapping, CONFIG_OFFSET, *values)
                struct.pack_into("<I", self.mapping, CONFIG_OFFSET + 8, sequence)
            self.mapping.close()
            self.mapping = None
            log("Bridge unloaded: hooks removed, references cleared, mapping closed")
        return True

    def shutdown_requested(self):
        for _ in range(3):
            before = struct.unpack_from("<I", self.mapping, CONFIG_OFFSET + 8)[0]
            if before & 1:
                continue
            values = CONFIG.unpack_from(self.mapping, CONFIG_OFFSET)
            after = struct.unpack_from("<I", self.mapping, CONFIG_OFFSET + 8)[0]
            if before == after and not after & 1:
                return values[0] == CONFIG_MAGIC and values[1] == VERSION and bool(values[7] & SHUTDOWN_REQUEST)
        return False

    def player_options(self):
        for _ in range(3):
            before = struct.unpack_from("<I", self.mapping, CONFIG_OFFSET + 8)[0]
            if before & 1:
                continue
            values = CONFIG.unpack_from(self.mapping, CONFIG_OFFSET)
            after = struct.unpack_from("<I", self.mapping, CONFIG_OFFSET + 8)[0]
            if before == after and not after & 1 and values[0] == CONFIG_MAGIC and values[1] == VERSION:
                return values[7] & PLAYER_OPTION_MASK
        return 0

    def player_settings(self):
        for _ in range(3):
            before = struct.unpack_from("<I", self.mapping, CONFIG_OFFSET + 8)[0]
            if before & 1:
                continue
            values = PLAYER_SETTINGS.unpack_from(self.mapping, PLAYER_SETTINGS_OFFSET)
            after = struct.unpack_from("<I", self.mapping, CONFIG_OFFSET + 8)[0]
            if before == after and not after & 1:
                features, move_speed, player_time, jump_height = values
                if all(math.isfinite(value) for value in (move_speed, player_time, jump_height)):
                    return (features, max(0.5, min(move_speed, 5.0)),
                            max(0.25, min(player_time, 3.0)), max(0.5, min(jump_height, 5.0)))
        return 0, 1.0, 1.0, 1.0

    def config(self):
        for _ in range(3):
            before = struct.unpack_from("<I", self.mapping, CONFIG_OFFSET + 8)[0]
            if before & 1:
                continue
            values = CONFIG.unpack_from(self.mapping, CONFIG_OFFSET)
            after = struct.unpack_from("<I", self.mapping, CONFIG_OFFSET + 8)[0]
            if before != after or after & 1:
                continue
            magic, version, _, enabled, distance, limit, hz, control = values
            if magic == CONFIG_MAGIC and version == VERSION and math.isfinite(distance) and math.isfinite(hz):
                return (bool(enabled), max(10.0, min(distance, 500.0)), max(1, min(limit, 64)),
                        max(5.0, min(hz, 240.0)), bool(control & TELEPORT_REQUEST))
        return True, 150.0, 64, DEFAULT_UPDATE_HZ, False

    def aim_teleport_requested(self):
        for _ in range(3):
            before = struct.unpack_from('<I', self.mapping, CONFIG_OFFSET + 8)[0]
            if before & 1:
                continue
            values = CONFIG.unpack_from(self.mapping, CONFIG_OFFSET)
            after = struct.unpack_from('<I', self.mapping, CONFIG_OFFSET + 8)[0]
            if before == after and not after & 1 and values[0] == CONFIG_MAGIC and values[1] == VERSION:
                return bool(values[7] & AIM_TELEPORT_REQUEST)
        return False

    def clear_teleport_request(self, request=TELEPORT_REQUEST):
        for _ in range(3):
            before = struct.unpack_from('<I', self.mapping, CONFIG_OFFSET + 8)[0]
            if before & 1:
                continue
            values = CONFIG.unpack_from(self.mapping, CONFIG_OFFSET)
            after = struct.unpack_from('<I', self.mapping, CONFIG_OFFSET + 8)[0]
            if before != after or after & 1:
                continue
            if values[0] != CONFIG_MAGIC or values[1] != VERSION or not (values[7] & request):
                return
            next_sequence = (before + 2) & 0xFFFFFFFE
            struct.pack_into('<I', self.mapping, CONFIG_OFFSET + 8, next_sequence | 1)
            struct.pack_into('<I', self.mapping, CONFIG_OFFSET + 28, values[7] & ~request)
            struct.pack_into('<I', self.mapping, CONFIG_OFFSET + 8, next_sequence)
            return

    def update_inventory(self, now):
        for _ in range(3):
            before = struct.unpack_from('<I', self.mapping, INVENTORY_OFFSET)[0]
            if before & 1:
                continue
            request = INVENTORY_TRANSFER.unpack_from(self.mapping, INVENTORY_OFFSET)
            after = struct.unpack_from('<I', self.mapping, INVENTORY_OFFSET)[0]
            if before != after or after & 1:
                continue
            if after and after != self.inventory_request_sequence:
                self.inventory_request_sequence = after
                try:
                    if self.player_protection is None:
                        raise RuntimeError('Player currency bridge is unavailable')
                    self.player_protection.add_currency(request[1], request[2])
                except Exception as error:
                    log(f'Inventory currency edit failed: {type(error).__name__}: {error}')
                self.last_inventory_refresh = 0.0
            break
        if self.player_protection is None or now - self.last_inventory_refresh < 0.5:
            return
        try:
            values, available = self.player_protection.inventory_snapshot()
        except Exception as error:
            values, available = [0, 0], 0
            log(f'Inventory currency read failed: {type(error).__name__}: {error}')
        sequence = struct.unpack_from('<I', self.mapping, INVENTORY_OFFSET + 16)[0]
        next_sequence = (sequence + 2) & 0xFFFFFFFE
        struct.pack_into('<I', self.mapping, INVENTORY_OFFSET + 16, next_sequence | 1)
        struct.pack_into('<I', self.mapping, INVENTORY_OFFSET + 20, available)
        struct.pack_into('<2Q', self.mapping, INVENTORY_OFFSET + 24, *values)
        struct.pack_into('<I', self.mapping, INVENTORY_OFFSET + 16, next_sequence)
        self.last_inventory_refresh = now

    def sample_due(self, now, hz):
        interval = 1.0 / hz
        if self.tick_rate != hz or now >= self.next_tick + interval:
            self.tick_rate = hz
            self.next_tick = now
        if now + 0.000001 < self.next_tick:
            return False
        self.next_tick += interval
        return True

    def publish(self, width, height, segments, actors, status, message):
        if self.mapping is None:
            return
        count = min(len(segments), MAX_SEGMENTS)
        names = self.name_labels[:64]
        self.sequence = (self.sequence + 2) & 0xFFFFFFFE
        # x64 store ordering plus separate writes keep the sequence odd until the frame is complete.
        struct.pack_into("<I", self.mapping, 8, self.sequence | 1)
        self.mapping[:HEADER.size] = HEADER.pack(
            MAGIC, VERSION, self.sequence | 1, os.getpid(), int(width), int(height), self.clock(),
            count, actors, status, len(names), 0, 0,
            message.encode("utf-8", errors="replace")[:255].ljust(256, b"\0"),
        )
        offset = HEADER.size
        for segment in segments[:count]:
            SEGMENT.pack_into(self.mapping, offset, *segment)
            offset += SEGMENT.size
        offset = NAMES_OFFSET
        for x, y, distance, actor_id, text in names:
            encoded = text.encode("utf-8", errors="replace")[:63]
            while encoded:
                try:
                    encoded.decode("utf-8")
                    break
                except UnicodeDecodeError:
                    encoded = encoded[:-1]
            NAME_LABEL.pack_into(self.mapping, offset, x, y, distance, actor_id,
                                 encoded.ljust(64, b"\0"))
            offset += NAME_LABEL.size
        struct.pack_into("<I", self.mapping, 8, self.sequence)

    def initialize_engine_types(self):
        if self.statics is None:
            self.statics = unrealsdk.find_class("/Script/Engine.GameplayStatics").ClassDefaultObject
            self.pawn_class = unrealsdk.find_class("/Script/Engine.Pawn")
            self.mesh_class = unrealsdk.find_class("/Script/Engine.SkeletalMeshComponent")

    def text_to_string(self, text):
        converted = self.text_library.Conv_TextToString(InText=text)
        if isinstance(converted, tuple):
            if len(converted) != 2:
                raise TypeError(f'Unexpected text conversion result: {converted!r}')
            converted = converted[0]
        return str(converted).strip()

    def display_name(self, actor):
        try:
            if self.character_names is None:
                module = load_bridge_module('bl4_character_names', 'character_names.py')
                self.character_names = module.CharacterNames()
            cached = self.character_names.read(actor)
            if cached:
                if cached not in self.logged_display_names:
                    log(f'Nameplate cache name={cached!r}; actor={actor.Name}')
                    self.logged_display_names.add(cached)
                return cached
        except Exception as error:
            key = 'nameplate_cache:' + str(getattr(getattr(actor, 'Class', None), 'Name', 'unknown'))
            if key not in self.logged_name_errors:
                log(f'Nameplate cache unavailable: {type(error).__name__}: {error}')
                self.logged_name_errors.add(key)
        try:
            rep_prop = actor.Class._find_prop('UXNameRepData')
            if str(rep_prop.Struct.Name) == 'OakCharacterUINameRepData':
                rep_data = actor._get_field(rep_prop)
                display_prop = rep_prop.Struct._find_prop('DisplayDef')
                display_def = rep_data._get_field(display_prop)
                if self.oak_boss_statics is None:
                    self.oak_boss_statics = unrealsdk.find_class(
                        '/Script/OakGame.OakBossStatics').ClassDefaultObject
                if self.text_library is None:
                    self.text_library = unrealsdk.find_class(
                        '/Script/Engine.KismetTextLibrary').ClassDefaultObject
                text = self.oak_boss_statics.GetTextFromUICharacterName(UIName=display_def)
                localized = self.text_to_string(text)
                source_result = self.text_library.GetTextSourceString(Text=text)
                if isinstance(source_result, tuple):
                    source_result = source_result[0]
                source = str(source_result)
                text_id_summary = 'unavailable'
                table_hit = 'not queried'
                try:
                    text_id = self.text_library.GetTextId(Text=text, OutNamespace='', OutKey='')
                    if isinstance(text_id, tuple) and len(text_id) == 3:
                        has_id, namespace, key = text_id
                        text_id_summary = repr((has_id, namespace, key))
                        if has_id:
                            found = self.text_library.FindTextInLocalizationTable(
                                NameSpace=namespace, Key=key, OutText=text, SourceString=source)
                            if isinstance(found, tuple) and len(found) == 2:
                                table_hit = bool(found[0])
                                if table_hit:
                                    localized = self.text_to_string(found[1])
                    else:
                        text_id_summary = repr(text_id)
                except Exception as error:
                    table_hit = f'error:{type(error).__name__}:{error}'
                if localized and localized.lower() not in ('none', 'null'):
                    if localized not in self.logged_display_names:
                        try:
                            if self.internationalization is None:
                                self.internationalization = unrealsdk.find_class(
                                    '/Script/Engine.KismetInternationalizationLibrary').ClassDefaultObject
                            culture = self.internationalization.GetCurrentCulture()
                            log(f'Enemy name culture={culture}; source={source}; text_id={text_id_summary}; table_hit={table_hit}; localized={localized}')
                        except Exception as diagnostic_error:
                            log(f'Enemy localized name={localized}; culture diagnostic failed: {diagnostic_error}')
                        self.logged_display_names.add(localized)
                    return localized
        except Exception as error:
            class_name = str(getattr(getattr(actor, 'Class', None), 'Name', 'unknown'))
            if class_name not in self.logged_name_errors:
                log(f'Localized enemy name lookup failed for {class_name}: {type(error).__name__}: {error}')
                self.logged_name_errors.add(class_name)
        try:
            if self.name_library is None:
                self.name_library = unrealsdk.find_class(
                    "/Script/Engine.KismetSystemLibrary").ClassDefaultObject
            text = str(self.name_library.GetDisplayName(Object=actor)).strip()
            if text and text.lower() not in ("none", "null"):
                return text
        except Exception:
            pass
        raw = str(getattr(actor, "Name", ""))
        return re.sub(r"_C(?:_\d+)?$", "", raw).replace("_", " ").strip()

    def nameplate_text(self, actor):
        name = self.display_name(actor)
        try:
            if self.balance_library is None:
                self.balance_library = unrealsdk.find_class(
                    "/Script/GbxGame.BalanceBlueprintLibrary").ClassDefaultObject
            result = self.balance_library.GetBalancedActorLevel(
                OwnerContext=actor, ExperienceLevel=0, GameStage=0)
            if not isinstance(result, tuple) or len(result) != 3:
                raise TypeError("GetBalancedActorLevel returned an unexpected SDK signature: " + repr(result))
            success, level, game_stage = result
            level = int(level)
            if not bool(success) or not 0 < level <= 1000:
                return name
            if level not in self.logged_enemy_levels:
                log(f"Nameplate SDK level={level}; game_stage={int(game_stage)}; actor={actor.Name}; name={name!r}")
                self.logged_enemy_levels.add(level)
            return f"{level}级\x1f{name}"
        except Exception as error:
            class_name = str(getattr(getattr(actor, "Class", None), "Name", "unknown"))
            key = "nameplate_level:" + class_name
            if key not in self.logged_name_errors:
                log(f"Nameplate SDK level unavailable for {class_name}: {type(error).__name__}: {error}")
                self.logged_name_errors.add(key)
            return name

    def enemy_vitals(self, actor):
        """Read the SDK health-state handles and their authoritative pool ratios."""
        health_ratio = None
        armor_ratio = None
        health_color = None
        armor_color = None
        try:
            health_prop = actor.Class._find_prop('HealthState')
            if str(health_prop.Struct.Name) not in ('OakCharacterHealthState', 'GbxHealthState'):
                raise RuntimeError(f'Unsupported health state: {health_prop.Struct.Name}')
            states_prop = health_prop.Struct._find_prop('HealthTypeStates')
            if type(states_prop).__name__ != 'ZArrayProperty' or str(states_prop.Inner.Struct.Name) != 'HealthTypeState':
                raise RuntimeError('HealthTypeStates does not match SDK FHealthTypeState[]')
            if self.damage_statics is None:
                self.damage_statics = unrealsdk.find_class(
                    '/Script/GbxGame.DamageStatics').ClassDefaultObject
            state = actor._get_field(health_prop)
            for entry in getattr(state, 'HealthTypeStates'):
                handle = entry.HealthType
                type_name = str(handle)
                if type_name not in self.logged_health_types:
                    log(f'Enemy health type SDK handle={type_name!r}; actor_class={actor.Class.Name}')
                    self.logged_health_types.add(type_name)
                normalized = type_name.lower()
                color_match = re.search(r'DisplayColor: <HealthUIType\.([A-Za-z0-9_]+):\s*(\d+)>', type_name)
                variation_match = re.search(r'Variation: <HealthVariation\.([A-Za-z0-9_]+):\s*(\d+)>', type_name)
                if color_match is None or variation_match is None:
                    raise RuntimeError('Health type handle omitted SDK color/variation metadata')
                color_name, color_value = color_match.group(1), int(color_match.group(2))
                variation_name = variation_match.group(1)
                if not 0 <= color_value < 8:
                    raise RuntimeError(f'Unknown SDK health UI color: {color_value}')
                if variation_name in ('IsShield', 'IsOvershield') or color_name in ('EnergyBlue', 'OvershieldTeal'):
                    key = 'armor'
                elif color_name in ('FleshRed', 'ArmorYellow'):
                    key = 'health'
                else:
                    key = 'health' if ('flesh' in normalized or 'health' in normalized) else 'armor'
                layer = int(self.damage_statics.GetHealthPoolLayerOfType(
                    Context=actor, HealthType=handle, bTopDown=True))
                if layer < 0:
                    continue
                ratio = float(self.damage_statics.GetHealthPoolPercent(Context=actor, layer=layer))
                if not math.isfinite(ratio):
                    continue
                ratio = max(0.0, min(1.0, ratio))
                if key == 'health' and health_ratio is None:
                    health_ratio = ratio
                    health_color = color_value
                elif key == 'armor' and armor_ratio is None:
                    armor_ratio = ratio
                    armor_color = color_value
            return health_ratio, armor_ratio, health_color, armor_color
        except Exception as error:
            class_name = str(getattr(getattr(actor, 'Class', None), 'Name', 'unknown'))
            key = 'nameplate_vitals:' + class_name
            if key not in self.logged_name_errors:
                log(f'Nameplate health API unavailable for {class_name}: {type(error).__name__}: {error}')
                self.logged_name_errors.add(key)
            return None, None, None, None

    def scan(self, pc, local_pawn, distance_limit, actor_limit):
        self.initialize_engine_types()
        actors = out_value(self.statics.GetAllActorsOfClass(
            WorldContextObject=pc, ActorClass=self.pawn_class, OutActors=[]))
        records = []
        active_meshes = set()
        actor_ids = {}
        errors = []
        self.dead_actors_filtered = 0
        ox, oy, oz = xyz(local_pawn.K2_GetActorLocation())
        nearby = []
        for actor in actors:
            if actor is None or same_object(actor, local_pawn):
                continue
            try:
                actor_class = getattr(actor, 'Class', None)
                if actor_class is not None:
                    class_id = actor_class._get_address()
                    if class_id not in self.health_layouts:
                        try:
                            self.health_layouts[class_id] = health_layout(actor_class)
                        except Exception:
                            self.health_layouts[class_id] = None
                    health = self.health_layouts[class_id]
                    if health is not None:
                        if int(actor._get_field(health[0])) == health[1]:
                            self.dead_actors_filtered += 1
                            continue
                        if health[2] is not None and int(actor._get_field(health[2])) != health[3]:
                            self.dead_actors_filtered += 1
                            continue
                x, y, z = xyz(actor.K2_GetActorLocation())
                distance = math.sqrt((x - ox)**2 + (y - oy)**2 + (z - oz)**2) / 100.0
                if math.isfinite(distance) and distance <= distance_limit:
                    nearby.append((distance, actor))
            except Exception as error:
                if len(errors) < 3:
                    errors.append(f"Pawn location: {type(error).__name__}: {error}")
        nearby.sort(key=lambda entry: entry[0])
        for _, actor in nearby[:actor_limit]:
            try:
                mesh = getattr(actor, "Mesh", None)
                if mesh is None:
                    method = getattr(actor, "GetComponentByClass", None)
                    if method is None:
                        method = getattr(actor, "K2_GetComponentByClass", None)
                    if method is None:
                        raise AttributeError("Pawn has no skeletal component accessor")
                    mesh = method(ComponentClass=self.mesh_class)
                if mesh is None:
                    continue
                count = int(mesh.GetNumBones())
                if count <= 1 or count > 2048:
                    continue
                address = mesh._get_address() if hasattr(mesh, "_get_address") else id(mesh)
                asset = getattr(mesh, "SkeletalMesh", None)
                asset_address = asset._get_address() if asset is not None else None
                key = (address, count, asset_address)
                cached = self.topology_cache.get(key)
                now = time.monotonic()
                if cached is not None and cached[0]() is not None and (asset_address is not None or now - cached[-1] < 2.0):
                    _, names, edges, head_edge, foot_edges, _ = cached
                else:
                    names = [str(mesh.GetBoneName(BoneIndex=i)) for i in range(count)]
                    parents = [str(mesh.GetParentBone(BoneName=name)) for name in names]
                    force_non_humanoid = str(getattr(actor, 'Name', '')).casefold().startswith('char_beast')
                    edges = body_edges(names, parents, force_non_humanoid)
                    if force_non_humanoid:
                        log(f'Non-humanoid topology: actor={actor.Name}; bones={count}; edges={len(edges)}')
                    normalized = [re.sub(r"[^a-z0-9]", "", name.lower()) for name in names]
                    head_edge = next((edge for edge in edges
                                      if normalized[edge[1]] in ("head", "bhead", "head01", "head1")), None)
                    foot_edges = {edge for edge in edges
                                  if any(part in normalized[i] for i in edge
                                         for part in ("toe", "forefoot", "ballof", "football", "footsole"))}
                    self.topology_cache[key] = (WeakPointer(mesh), names, edges, head_edge, foot_edges, now)
                active_meshes.add(key)
                if edges:
                    actor_ref = WeakPointer(actor)
                    actor_key = (actor._get_address(), key)
                    existing = self.actor_ids.get(actor_key)
                    if existing is not None and same_object(existing[0](), actor):
                        actor_id = existing[1]
                    else:
                        self.next_actor_id = self.next_actor_id % 0x3FFFF + 1
                        actor_id = self.next_actor_id
                    actor_ids[actor_key] = (actor_ref, actor_id)
                    health_ratio, armor_ratio, health_color, armor_color = self.enemy_vitals(actor)
                    records.append((actor_ref, WeakPointer(mesh), names, edges, head_edge, foot_edges,
                                    actor_id << 12, self.nameplate_text(actor), health_ratio, armor_ratio,
                                    health_color, armor_color))
            except Exception as error:
                if len(errors) < 3:
                    errors.append(f"{getattr(actor, 'Name', '?')}: {type(error).__name__}: {error}")
        self.records = records
        self.actor_ids = actor_ids
        self.topology_cache = {key: value for key, value in self.topology_cache.items() if key in active_meshes}
        if errors and not records:
            raise RuntimeError("No readable skeletal pawn: " + " | ".join(errors))

    def project(self, pc, location):
        if self.screen_location is None:
            self.screen_location = unrealsdk.make_struct("/Script/CoreUObject.Vector2D", X=0.0, Y=0.0)
        result = pc.ProjectWorldLocationToScreen(
            WorldLocation=location, ScreenLocation=self.screen_location, bPlayerViewportRelative=False)
        if not isinstance(result, tuple) or len(result) != 2:
            raise TypeError("ProjectWorldLocationToScreen returned an unexpected signature")
        success, point = result
        if not success:
            return None
        x, y = float(point.X), float(point.Y)
        return (x, y) if math.isfinite(x) and math.isfinite(y) and abs(x) <= 2000000 and abs(y) <= 2000000 else None

    @staticmethod
    def viewport_size(pc):
        # BL4's GetViewportSize has two required out parameters in pyunrealsdk.
        result = pc.GetViewportSize(SizeX=0, SizeY=0)
        if not isinstance(result, tuple) or len(result) != 3:
            raise TypeError("GetViewportSize returned an unexpected signature: " + repr(result))
        _, width, height = result
        width, height = int(width), int(height)
        if width <= 0 or height <= 0:
            raise ValueError(f"Invalid player viewport: {width}x{height}")
        return width, height

    def collect(self, pc, local_pawn, distance_limit, actor_limit):
        self.name_labels = []
        ox, oy, oz = xyz(local_pawn.K2_GetActorLocation())
        candidates = []
        for record in self.records:
            actor, mesh = record[0](), record[1]()
            if actor is None or mesh is None or same_object(actor, local_pawn):
                continue
            x, y, z = xyz(actor.K2_GetActorLocation())
            distance = math.sqrt((x - ox)**2 + (y - oy)**2 + (z - oz)**2) / 100.0
            if math.isfinite(distance) and distance <= distance_limit:
                candidates.append((distance, mesh, *record[2:]))
        candidates.sort(key=lambda entry: entry[0])
        segments = []
        actor_count = 0
        for distance, mesh, names, edges, head_edge, foot_edges, actor_id, display_name, health_ratio, armor_ratio, health_color, armor_color in candidates[:actor_limit]:
            points = {}
            start_count = len(segments)
            for edge in edges:
                parent, child = edge
                for index in (parent, child):
                    if index not in points:
                        points[index] = self.project(pc, mesh.GetSocketLocation(InSocketName=names[index]))
                a, b = points[parent], points[child]
                if edge in foot_edges or a is None or b is None or (a[0] - b[0])**2 + (a[1] - b[1])**2 < 0.25:
                    continue
                segments.append((*a, *b, distance, actor_id | child))
                if len(segments) >= MAX_SEGMENTS - 2:
                    break
            if head_edge is not None:
                neck, head = map(points.get, head_edge)
                if neck is not None and head is not None:
                    radius = max(2.0, min(math.hypot(head[0] - neck[0], head[1] - neck[1]) * 0.8, 80.0))
                    segments.append((*head, radius, radius, distance, HEAD_FLAG | actor_id))
            visible = [point for point in points.values() if point is not None]
            if len(visible) > 1:
                left, right = min(p[0] for p in visible), max(p[0] for p in visible)
                top, bottom = min(p[1] for p in visible), max(p[1] for p in visible)
                if right - left > 1 and bottom - top > 1:
                    pad = max(3.0, (bottom - top) * 0.06)
                    clamp = lambda value: max(-2000000.0, min(2000000.0, value))
                    segments.append((clamp(left-pad), clamp(top-pad), clamp(right+pad), clamp(bottom+pad), distance, BOX_FLAG | actor_id))
                    if display_name:
                        self.name_labels.append(((left + right) * 0.5, top - 4.0, distance, actor_id >> 12, display_name))
                    if health_ratio is not None or armor_ratio is not None:
                        self.name_labels.append((health_ratio if health_ratio is not None else -1.0,
                                                 armor_ratio if armor_ratio is not None else -1.0,
                                                 distance, 0x80000000 | ((health_color or 0) << 21) |
                                                 ((armor_color or 0) << 18) | (actor_id >> 12), ''))
                    if health_ratio is not None or armor_ratio is not None:
                        self.name_labels.append((health_ratio if health_ratio is not None else -1.0,
                                                 armor_ratio if armor_ratio is not None else -1.0,
                                                 distance, (actor_id >> 12) | 0x80000000, ''))
            actor_count += len(segments) > start_count
            if len(segments) >= MAX_SEGMENTS - 2:
                break
        return segments, actor_count

    def tick(self, *_):
        if self.mapping is None or self.in_tick:
            return
        # Handle End even when ESP is disabled or the normal update is throttled.
        if self.stopping or self.shutdown_requested():
            self.in_tick = True
            try:
                if self.stop(acknowledge=True):
                    # Keep the SDK menu state consistent without changing startup settings.
                    if self is bridge and mod.is_enabled:
                        mod.disable(dont_update_setting=True)
            finally:
                self.in_tick = False
            return
        now = time.monotonic()
        if self.aim is not None:
            try:
                self.aim.tick()
            except Exception:
                if now - self.last_error >= 5:
                    log('Aim command failed: ' + traceback.format_exc())
                    self.last_error = now
        if self.player_protection is not None:
            try:
                self.player_protection.tick(self.player_options(), self.player_settings())
            except Exception:
                if now - self.last_error >= 5:
                    log('Player protection failed: ' + traceback.format_exc())
                    self.last_error = now
        enabled, distance, limit, hz, teleport_requested = self.config()
        if teleport_requested:
            try:
                if self.player_protection is not None:
                    self.player_protection.teleport_to_current_marker()
            except Exception as error:
                log(f'Waypoint teleport failed: {type(error).__name__}: {error}')
            finally:
                self.clear_teleport_request()
        if self.aim_teleport_requested():
            try:
                if self.player_protection is not None:
                    self.player_protection.teleport_to_aimed_location()
            except Exception as error:
                log(f'Aim teleport failed: {type(error).__name__}: {error}')
            finally:
                self.clear_teleport_request(AIM_TELEPORT_REQUEST)
        self.update_inventory(now)
        if not self.sample_due(now, 2.0 if self.native is not None else (hz if enabled else 5.0)):
            return
        self.in_tick = True
        try:
            if self.native is None:
                self.name_labels = []
            if not self.received_tick:
                log("First game-thread callback received")
                self.received_tick = True
            if not enabled:
                self.name_labels = []
                if self.native is not None:
                    self.native.descriptors.clear()
                    self.native.restore_pose_updates(set())
                    self.native.publish(0, 0, 0, 0, 0, 0)
                self.publish(0, 0, (), 0, 4, "Skeleton disabled")
                return
            pc = get_pc(possibly_loading=True)
            pawn = None if pc is None else pc.Pawn
            if pawn is None:
                self.name_labels = []
                if self.native is not None:
                    self.native.descriptors.clear()
                    self.native.restore_pose_updates(set())
                    self.native.publish(0, 0, 0, 0, 0, 0)
                self.records.clear()
                self.actor_ids.clear()
                self.pawn_ref = WeakPointer()
                self.publish(0, 0, (), 0, 1, "Waiting for a loaded character")
                return
            width, height = self.viewport_size(pc)
            if width <= 0 or height <= 0:
                if self.native is not None:
                    self.native.descriptors.clear()
                    self.native.restore_pose_updates(set())
                    self.native.publish(0, 0, 0, 0, 0, 0)
                self.publish(0, 0, (), 0, 1, "Waiting for game viewport")
                return
            if self.native is not None:
                if not same_object(self.pawn_ref(), pawn):
                    self.records.clear()
                    self.native.descriptors.clear()
                    self.native.validated.clear()
                    self.pawn_ref = WeakPointer(pawn)
                actors = self.native.update(self, pc, pawn, distance, limit, width, height)
                self.publish(width, height, (), actors, 2, 'Native batch pose reader; Python discovery 2Hz')
                if now - self.last_alive_log > 30:
                    log(f'Native discovery: {actors} validated meshes; pose/projection run in C++ render thread')
                    self.last_alive_log = now
                return
            if not same_object(self.pawn_ref(), pawn) or now - self.last_scan >= 0.75:
                self.pawn_ref = WeakPointer(pawn)
                self.scan(pc, pawn, distance, limit)
                self.last_scan = now
            segments, actors = self.collect(pc, pawn, distance, limit)
            self.publish(width, height, segments, actors, 2, "Real skeletal hierarchy; no occlusion test")
            if actors and now - self.last_alive_log > 30:
                log(f"Active: {width}x{height}, {actors} characters, {len(segments)} bone segments")
                self.last_alive_log = now
        except Exception as error:
            if self.native is not None:
                self.native.descriptors.clear()
                self.native.restore_pose_updates(set())
                self.native.publish(0, 0, 0, 0, 0, 0)
            self.publish(0, 0, (), 0, 3, f"{type(error).__name__}: {error}; see SDK console")
            if now - self.last_error >= 5:
                log(traceback.format_exc())
                self.last_error = now
        finally:
            self.in_tick = False


bridge = Bridge()
mod = build_mod(
    name="透视数据插件", author="Local", version="3.4.0",
    description="Actual skeletal pawn data for the Dear ImGui skeleton overlay.",
    supported_games=Game.Oak2, hooks=[], keybinds=[], options=[],
    on_enable=bridge.start, on_disable=bridge.stop,
)
if not mod.is_enabled:
    mod.enable()
