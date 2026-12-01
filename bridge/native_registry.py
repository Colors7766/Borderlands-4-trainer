"""Slow object discovery/validation only. C++ reads poses and camera each frame."""
import ctypes
from ctypes import wintypes as w
import math
import mmap
import os
import struct
import time

HEADER = struct.Struct('<4I3Q6I2Q4I')
ACTOR = struct.Struct('<5Q9I8HI64s')
EDGE = struct.Struct('<2HI')
MAX_ACTORS, MAX_EDGES = 64, 256
ACTOR_SIZE = ACTOR.size + EDGE.size * MAX_EDGES
SIZE = HEADER.size + MAX_ACTORS * ACTOR_SIZE
assert HEADER.size == 96 and ACTOR.size == 160 and ACTOR_SIZE == 2208
MAGIC = 0x4E505342
VERSION = 3


def with_display_name(descriptor, name):
    """Refresh only the existing name bytes; preserve the native pose/aim layout."""
    encoded = name.encode('utf-8', errors='replace')[:63].decode('utf-8', errors='ignore').encode('utf-8').ljust(64, b'\0')
    offset = ACTOR.size - 64
    if descriptor[offset:ACTOR.size] == encoded:
        return descriptor
    return descriptor[:offset] + encoded + descriptor[ACTOR.size:]


def _encode_vital_ratio(ratio):
    if ratio is None:
        return 0
    value = float(ratio)
    if not math.isfinite(value):
        return 0
    return int(round(max(0.0, min(1.0, value)) * 100.0))


def _encode_vital_color(color):
    return 0 if color is None else max(0, min(7, int(color)))


def with_vitals(descriptor, health, armor, health_color=None, armor_color=None):
    encoded = _encode_vital_ratio(health) | (_encode_vital_ratio(armor) << 7)
    encoded |= _encode_vital_color(health_color) << 14
    encoded |= _encode_vital_color(armor_color) << 17
    if health is not None:
        encoded |= 1 << 20
    if armor is not None:
        encoded |= 1 << 21
    if struct.unpack_from('<I', descriptor, 72)[0] == encoded:
        return descriptor
    updated = bytearray(descriptor)
    struct.pack_into('<I', updated, 72, encoded)
    return bytes(updated)


k = ctypes.WinDLL('kernel32', use_last_error=True)
k.GetCurrentProcess.restype = w.HANDLE
k.ReadProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k.ReadProcessMemory.restype = w.BOOL

def read(address, size):
    buffer = ctypes.create_string_buffer(size)
    copied = ctypes.c_size_t()
    if not k.ReadProcessMemory(k.GetCurrentProcess(), address, buffer, size, ctypes.byref(copied)) or copied.value != size:
        raise RuntimeError('Native memory snapshot unavailable')
    return buffer.raw

def world(transform, point):
    qx, qy, qz, qw = transform[:4]
    x, y, z = (point[i] * transform[8+i] for i in range(3))
    a, b, c = 2*(qy*z-qz*y), 2*(qz*x-qx*z), 2*(qx*y-qy*x)
    return (x+qw*a+qy*c-qz*b+transform[4], y+qw*b+qz*a-qx*c+transform[5], z+qw*c+qx*b-qy*a+transform[6])

def vec(value):
    return float(value.X), float(value.Y), float(value.Z)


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


def enum_member(enum_type, value):
    as_python_enum = getattr(enum_type, '_as_py', None)
    if as_python_enum is None:
        raise RuntimeError('Python enum conversion unavailable')
    python_enum = as_python_enum()
    member = python_enum(int(value))
    if int(member) != int(value):
        raise RuntimeError('Python enum conversion returned a different value')
    return member


def aim_fallback_index(names, edges):
    normalized = [''.join(ch for ch in name.lower() if ch.isalnum()) for name in names]
    for token in ('offset', 'body', 'core', 'center', 'centre', 'chassis', 'torso'):
        for index, name in enumerate(normalized):
            if name == token:
                return index
    degree = [0] * len(names)
    for parent, child in edges:
        degree[parent] += 1
        degree[child] += 1
    candidates = {joint for edge in edges for joint in edge}
    return max(candidates, key=lambda joint: (degree[joint], -joint)) if candidates else next(
        (index for index, name in enumerate(normalized) if name == 'root'), 0)


class NativeRegistry:
    def __init__(self, root, log):
        self.mapping = mmap.mmap(-1, SIZE, tagname=f'Local\\BL4BorderlandsESP_Native_{os.getpid()}')
        self.sequence = 0
        self.validated = {}
        self.validation_failures = set()
        self.last_scan = 0
        self.descriptors = []
        self.camera_key = None
        self.pose_overrides = {}
        self.pose_failures = set()
        self.health_layouts = {}
        self.controller = self.controller_class = self.controller_index = self.control_offset = 0
        self.log = log
        self.publish(0, 0, 0, 0, 0, 0)

    def close(self):
        self.restore_pose_updates(set())
        if self.mapping is not None:
            self.publish(0, 0, 0, 0, 0, 0)
            self.mapping.close()
            self.mapping = None
        self.validated.clear()
        self.validation_failures.clear()
        self.descriptors.clear()
        self.health_layouts.clear()

    def keep_pose_fresh(self, mesh, key):
        if key in self.pose_overrides:
            return
        prop = mesh.Class._find_prop('VisibilityBasedAnimTickOption')
        default_prop = mesh.Class._find_prop('bUseDefaultVisibilityBasedAnimTickOption')
        if type(prop).__name__ != 'ZEnumProperty' or int(prop.ElementSize) != 1 or prop.Enum is None:
            raise RuntimeError('Unrecognized visibility animation enum')
        if type(default_prop).__name__ != 'ZBoolProperty' or int(default_prop.ElementSize) != 1:
            raise RuntimeError('Unrecognized default visibility animation option')
        values = enum_values(prop.Enum)
        if values.get('alwaystickposeandrefreshbones') != 0:
            raise RuntimeError(f'Unverified always-refresh enum: {values!r}')
        original = int(mesh._get_field(prop))
        original_default = bool(mesh._get_field(default_prop))
        if original not in values.values():
            raise RuntimeError('Unknown original animation visibility option')
        if original == 0 and not original_default:
            return
        try:
            mesh._set_field(default_prop, False)
            mesh._set_field(prop, enum_member(prop.Enum, 0))
            if bool(mesh._get_field(default_prop)) or int(mesh._get_field(prop)) != 0:
                raise RuntimeError('Always-refresh pose option failed readback')
        except Exception:
            try:
                if not bool(mesh._get_field(default_prop)) and int(mesh._get_field(prop)) == 0:
                    mesh._set_field(prop, enum_member(prop.Enum, original))
                if bool(mesh._get_field(default_prop)) != original_default:
                    mesh._set_field(default_prop, original_default)
            except Exception:
                self.log(f'CRITICAL: pose override rollback failed for {mesh.Name}')
            raise
        from unrealsdk.unreal import WeakPointer
        self.pose_overrides[key] = (WeakPointer(mesh), default_prop, original_default, prop, original)
        self.pose_failures.discard(key)
        self.log(f'Pose refresh enabled: mesh={mesh.Name}; original={original}; default={int(original_default)}; forced=0')

    def restore_pose_updates(self, active):
        for key in list(self.pose_overrides):
            if key in active:
                continue
            mesh_ref, default_prop, original_default, prop, original = self.pose_overrides.pop(key)
            mesh = mesh_ref()
            if mesh is not None and mesh._get_address() == key[0]:
                try:
                    if not bool(mesh._get_field(default_prop)) and int(mesh._get_field(prop)) == 0:
                        mesh._set_field(prop, enum_member(prop.Enum, original))
                        mesh._set_field(default_prop, original_default)
                        self.log(f'Pose refresh restored: mesh={mesh.Name}; value={original}; default={int(original_default)}')
                except Exception as error:
                    self.log(f'Pose refresh restore failed for {mesh.Name}: {error}')
            self.pose_failures.discard(key)

    def publish(self, camera, camera_class, camera_index, pov_offset, width, height):
        self.sequence = (self.sequence + 2) & 0xFFFFFFFE
        struct.pack_into('<I', self.mapping, 8, self.sequence | 1)
        self.mapping[:HEADER.size] = HEADER.pack(MAGIC, VERSION, self.sequence | 1, os.getpid(),
            ctypes.windll.kernel32.GetTickCount64(), camera, camera_class, camera_index, pov_offset,
            len(self.descriptors) if camera else 0, width, height, 0,
            self.controller if camera else 0, self.controller_class, self.controller_index, self.control_offset, 0, 0)
        for i, descriptor in enumerate(self.descriptors if camera else []):
            start = HEADER.size + i * ACTOR_SIZE
            self.mapping[start:start + ACTOR_SIZE] = descriptor
        struct.pack_into('<I', self.mapping, 8, self.sequence)

    def update(self, bridge, pc, pawn, distance, limit, width, height):
        cm = pc.PlayerCameraManager
        camera = cm._get_address()
        cache_prop = cm.Class._find_prop('CameraCachePrivate')
        pov_offset = cache_prop.Offset_Internal + cache_prop.Struct._find_prop('POV').Offset_Internal
        if pov_offset != 0x1910:
            raise RuntimeError('Unvalidated native camera layout')
        identity = read(camera, 40)
        camera_index = struct.unpack_from('<I', identity, 12)[0]
        camera_class = struct.unpack_from('<Q', identity, 16)[0]
        camera_key = (camera, camera_index, width, height)
        if camera_key != self.camera_key:
            state = cm.CameraModeState
            base_param = state.Class._find('SetBaseRotation')._find_prop('NewRotation')
            if str(base_param.Struct.Name) != 'Rotator':
                raise RuntimeError('Unvalidated camera base setter signature')
            setter = pc.Class._find('SetControlRotation')
            if str(setter._find_prop('NewRotation').Struct.Name) != 'Rotator':
                raise RuntimeError('Unsupported aim rotation setter')
            if str(pc.Class._find_prop('ControlRotation').Struct.Name) != 'Rotator':
                raise RuntimeError('Unsupported control rotation property')
            control_prop = pc.Class._find_prop('ControlRotation')
            if control_prop.ElementSize != 24:
                raise RuntimeError('Unsupported native rotation size')
            controller = pc._get_address()
            control_identity = read(controller, 40)
            control_offset = int(control_prop.Offset_Internal)
            control_values = struct.unpack('<3d', read(controller + control_offset, 24))
            current_control = pc.ControlRotation
            if math.dist(control_values, (current_control.Pitch,current_control.Yaw,current_control.Roll)) > 0.001:
                raise RuntimeError('Native control rotation failed reflection comparison')
            self.controller, self.control_offset = controller, control_offset
            self.controller_class = struct.unpack_from('<Q', control_identity, 16)[0]
            self.controller_index = struct.unpack_from('<I', control_identity, 12)[0]
            pov = read(camera + pov_offset, 168)
            values = struct.unpack_from('<6df', pov)
            rot = cm.GetCameraRotation()
            if math.dist(values[:3], vec(cm.GetCameraLocation())) > 0.01 or math.dist(values[3:6],
                (rot.Pitch, rot.Yaw, rot.Roll)) > 0.01 or abs(values[6] - cm.GetFOVAngle()) > 0.001:
                raise RuntimeError('Native camera snapshot failed engine comparison')
            if pov[164] != 0:
                raise RuntimeError('Native projection requires perspective camera')
            self.validated.clear()
            self.camera_key = camera_key
            self.log(f'Native camera validated: POV=0x{pov_offset:x}; {width}x{height}')
            self.log(f'Native aim rotation validated: offset=0x{control_offset:x}; no rotation applied')
            self.log(f'Camera owning state validated: {state.Class.Name}.SetBaseRotation(NewRotation); no rotation applied')
        now = time.monotonic()
        if now - self.last_scan >= 1.0 or not bridge.records:
            bridge.scan(pc, pawn, distance, limit)
            self.last_scan = now
            descriptors = []
            active = set()
            active_meshes = set()
            for record in bridge.records[:MAX_ACTORS]:
                actor, mesh = record[0](), record[1]()
                if actor is None or mesh is None:
                    continue
                health_offset = 0
                dead_value = 0xff
                death_offset = 0
                alive_death_type = 0xff
                try:
                    class_id = actor.Class._get_address()
                    if class_id not in self.health_layouts:
                        try:
                            prop = actor.Class._find_prop('HealthCondition')
                            values = enum_values(getattr(prop, 'Enum', None))
                            if type(prop).__name__ != 'ZEnumProperty' or int(prop.ElementSize) != 1 or 'dead' not in values:
                                raise RuntimeError('Unrecognized HealthCondition enum')
                            death_prop = actor.Class._find_prop('DeathType')
                            death_values = enum_values(getattr(death_prop, 'Enum', None))
                            if type(death_prop).__name__ != 'ZEnumProperty' or int(death_prop.ElementSize) != 1 or 'none' not in death_values:
                                death_prop, death_offset_value, alive_death_value = None, 0, 0xff
                            else:
                                death_offset_value, alive_death_value = int(death_prop.Offset_Internal), death_values['none']
                            self.health_layouts[class_id] = (int(prop.Offset_Internal), values['dead'], prop,
                                death_offset_value, alive_death_value, death_prop)
                        except Exception:
                            self.health_layouts[class_id] = None
                    layout = self.health_layouts[class_id]
                    if layout is not None:
                        health_offset, dead_value, prop, death_offset, alive_death_type, death_prop = layout
                        raw_health = read(actor._get_address() + health_offset, 1)[0]
                        if raw_health != int(actor._get_field(prop)):
                            raise RuntimeError('HealthCondition byte/reflection mismatch')
                        if raw_health == dead_value:
                            continue
                        if death_prop is not None:
                            raw_death = read(actor._get_address() + death_offset, 1)[0]
                            if raw_death != int(actor._get_field(death_prop)):
                                raise RuntimeError('DeathType byte/reflection mismatch')
                            if raw_death != alive_death_type:
                                continue
                except Exception as error:
                    if actor.Class._get_address() not in self.health_layouts:
                        self.health_layouts[actor.Class._get_address()] = None
                        self.log(f'Health filter unavailable: {actor.Class.Name}: {error}')
                names, edges, head_edge, foot_edges, actor_id = record[2:7]
                if len(edges) > MAX_EDGES:
                    continue
                address = mesh._get_address()
                mesh_key = (address, mesh.Class._get_address())
                active_meshes.add(mesh_key)
                try:
                    self.keep_pose_fresh(mesh, mesh_key)
                except Exception as error:
                    if mesh_key not in self.pose_failures:
                        self.pose_failures.add(mesh_key)
                        self.log(f'Pose refresh unavailable for {mesh.Name}: {error}')
                data = read(address, 0x730)
                identity_key = (address, data[12:24], struct.unpack_from('<Q', data, 0x658)[0], actor_id)
                active.add(identity_key)
                if identity_key not in self.validated:
                    try:
                        self.validated[identity_key] = self.validate(bridge, actor, mesh, record, data, pc, cm, width, height, pov_offset,
                            health_offset, dead_value, death_offset, alive_death_type)
                        self.validation_failures.discard(identity_key)
                    except Exception as error:
                        # A newly spawned pawn can expose its mesh before its pose
                        # buffers are ready. Do not permanently cache that transient
                        # validation failure; retry it on the next discovery pass.
                        if identity_key not in self.validation_failures:
                            self.validation_failures.add(identity_key)
                            self.log(f'Native mesh validation deferred: {actor.Name}: {error}')
                        continue
                descriptor = self.validated.get(identity_key)
                if descriptor is not None:
                    descriptor = with_display_name(descriptor, record[7])
                    descriptor = with_vitals(descriptor, record[8], record[9], record[10], record[11])
                    self.validated[identity_key] = descriptor
                    descriptors.append(descriptor)
            self.validated = {key:value for key,value in self.validated.items() if key in active}
            self.validation_failures.intersection_update(active)
            self.restore_pose_updates(active_meshes)
            self.descriptors = descriptors
        self.publish(camera, camera_class, camera_index, pov_offset, width, height)
        return len(self.descriptors)

    def validate(self, bridge, actor, mesh, record, data, pc, cm, width, height, pov_offset, health_offset, dead_value, death_offset, alive_death_type):
        names, edges, head_edge, foot_edges, actor_id = record[2:7]
        display_name = record[7] if len(record) > 7 else ''
        if mesh.Class._find_prop('SkeletalMesh').Offset_Internal != 0x658:
            raise RuntimeError('Mesh asset offset differs')
        index = struct.unpack_from('<I', data, 0x718)[0]
        if index not in (0, 1):
            raise RuntimeError('Pose buffer index out of range')
        ptr, count, capacity = struct.unpack_from('<Qii', data, 0x6d0 + 16 * index)
        if count != len(names) or not count <= capacity <= 4096:
            raise RuntimeError('Pose array count mismatch')
        pose = read(ptr, count * 96)
        component = struct.unpack_from('<12d', data, 0x240)
        selected = sorted({i for edge in edges for i in edge})
        # Independently compare every displayed joint, once per discovered mesh.
        max_error = 0.0
        screen_error = 0.0
        visible_samples = 0
        camera_values = struct.unpack_from('<6df', read(cm._get_address() + pov_offset, 168))
        pitch,yaw,roll = map(math.radians, camera_values[3:6])
        sp,cp,sy,cy,sr,cr = math.sin(pitch),math.cos(pitch),math.sin(yaw),math.cos(yaw),math.sin(roll),math.cos(roll)
        forward=(cp*cy,cp*sy,sp); right=(sr*sp*cy-cr*sy,sr*sp*sy+cr*cy,-sr*cp);up=(-(cr*sp*cy+sr*sy),cy*sr-cr*sp*sy,cr*cp)
        focal=width/2/math.tan(math.radians(camera_values[6])/2)
        for i in selected:
            tr = struct.unpack_from('<12d', pose, 96*i)
            if not all(math.isfinite(v) for v in tr[:11]) or abs(sum(v*v for v in tr[:4])-1)>0.01:
                raise RuntimeError('Invalid pose quaternion')
            predicted = world(component, tr[4:7])
            actual_location = mesh.GetSocketLocation(InSocketName=names[i])
            max_error = max(max_error, math.dist(predicted, vec(actual_location)))
            actual_screen = bridge.project(pc, actual_location)
            if actual_screen is not None:
                delta = [predicted[j]-camera_values[j] for j in range(3)]
                dot = lambda axis: sum(delta[j]*axis[j] for j in range(3))
                depth = dot(forward)
                if depth > 1:
                    predicted_screen = (width/2+dot(right)*focal/depth, height/2-dot(up)*focal/depth)
                    screen_error = max(screen_error, math.dist(predicted_screen, actual_screen))
                    visible_samples += 1
        if max_error > 0.1 or screen_error > 0.5:
            raise RuntimeError(f'Engine comparison failed: world={max_error:.4f}cm screen={screen_error:.3f}px')
        if read(mesh._get_address() + 0x718, 4) != struct.pack('<I', index):
            raise RuntimeError('Pose buffer changed during validation')
        head,neck = (head_edge[1],head_edge[0]) if head_edge else (0xffff,0xffff)
        normalized = [''.join(ch for ch in name.lower() if ch.isalnum()) for name in names]
        chest_candidates = [i for i,name in enumerate(normalized) if name in ('chest','thorax','spine3','spine4','spine5','spinetop')]
        chest = chest_candidates[-1] if chest_candidates else 0xffff
        pelvis = next((i for i,name in enumerate(normalized) if name in ('hips','pelvis','spinebase')), 0xffff)
        aim_fallback = aim_fallback_index(names, edges)
        actor_identity = read(actor._get_address(), 40)
        packed = ACTOR.pack(mesh._get_address(), struct.unpack_from('<Q', data, 16)[0],
            struct.unpack_from('<Q', data, 0x658)[0], actor._get_address(),
            struct.unpack_from('<Q', actor_identity, 16)[0],
            struct.unpack_from('<I', data, 12)[0], actor_id, count, len(edges), 0x6d0, 0x718, 0x240,
            struct.unpack_from('<I', actor_identity, 12)[0], 0,
            head, neck, health_offset, dead_value, chest, pelvis, death_offset, alive_death_type, aim_fallback,
            display_name.encode('utf-8', errors='replace')[:63].decode('utf-8', errors='ignore').encode('utf-8').ljust(64, b'\0'))
        packed += b''.join(EDGE.pack(parent,child, int((parent,child) not in foot_edges)) for parent,child in edges)
        packed = packed.ljust(ACTOR_SIZE, b'\0')
        self.log(f'Native mesh validated: actor={actor.Name}; display_name={display_name!r}; bones={count}, joints={len(selected)}, world_error={max_error:.6f}cm, screen_error={screen_error:.4f}px, visible_samples={visible_samples}')
        return packed
