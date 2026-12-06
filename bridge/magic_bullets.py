"""Redirect the local player's active gun projectiles without changing the camera."""
import itertools
import math
import time

ENABLED = 0x200
FOV_SHIFT = 10


def xyz(vector):
    return float(vector.X), float(vector.Y), float(vector.Z)


def angular_distance(origin, forward, point, maximum_distance):
    delta = tuple(point[i] - origin[i] for i in range(3))
    distance = math.hypot(*delta)
    if not all(math.isfinite(v) for v in (*delta, *forward, distance)) or distance < 1 or distance > maximum_distance:
        return None
    dot = sum(delta[i] * forward[i] for i in range(3)) / distance
    return math.degrees(math.acos(max(-1.0, min(1.0, dot))))


def redirected_velocity(origin, velocity, target):
    direction = tuple(target[i] - origin[i] for i in range(3))
    speed = math.hypot(*velocity)
    length = math.hypot(*direction)
    if not all(math.isfinite(v) for v in (*direction, *velocity, speed, length)) or speed < 1 or length < 1:
        return None
    return tuple(value * speed / length for value in direction)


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


def aim_point(mesh, record):
    head = record[4]
    joint = head[1] if head is not None else aim_fallback_index(record[2], record[3])
    if joint < 0 or joint >= len(record[2]):
        return None
    return xyz(mesh.GetSocketLocation(InSocketName=record[2][joint]))


class MagicBullets:
    def __init__(self, bridge, sdk, get_pc, log):
        self.bridge, self.sdk, self.get_pc, self.log = bridge, sdk, get_pc, log
        self.world_key = None
        self.managers = []
        self.last_manager_scan = -1.0
        self.last_tick = -1.0
        self.tracking = {}
        self.redirect_count = 0
        self.last_redirect = None
        self.last_error = -10.0
        self.last_report = -10.0
        self.weapon_projectile_class = None
        self.statics = None

    def close(self):
        self.managers.clear()
        self.tracking.clear()
        self.world_key = None
        self.last_manager_scan = -1.0

    def _target(self, pc, character, fov, distance):
        camera = pc.PlayerCameraManager
        origin = xyz(camera.GetCameraLocation())
        rotation = camera.GetCameraRotation()
        pitch, yaw = math.radians(float(rotation.Pitch)), math.radians(float(rotation.Yaw))
        forward = (math.cos(pitch)*math.cos(yaw), math.cos(pitch)*math.sin(yaw), math.sin(pitch))
        best, best_angle = None, fov + 1e-7
        for record in self.bridge.records[:64]:
            try:
                actor, mesh = record[0](), record[1]()
                if actor is None or mesh is None or actor._get_address() == character._get_address():
                    continue
                health = self.bridge.health_layouts.get(actor.Class._get_address())
                if health is not None:
                    if int(actor._get_field(health[0])) == health[1]:
                        continue
                    if health[2] is not None and int(actor._get_field(health[2])) != health[3]:
                        continue
                if self.bridge.filter_friendlies and self.bridge.is_friendly(character, actor):
                    continue
                point = aim_point(mesh, record)
                if point is None:
                    continue
                angle = angular_distance(origin, forward, point, distance * 100.0)
                if angle is not None and angle <= fov and angle < best_angle:
                    best, best_angle = (actor, point, angle), angle
            except Exception:
                continue
        return best

    def _tracked_head(self, actor_address, character):
        for record in self.bridge.records[:64]:
            try:
                actor, mesh = record[0](), record[1]()
                if (actor is None or mesh is None or actor._get_address() != actor_address or
                        actor._get_address() == character._get_address()):
                    continue
                health = self.bridge.health_layouts.get(actor.Class._get_address())
                if health is not None:
                    if int(actor._get_field(health[0])) == health[1]:
                        return None
                    if health[2] is not None and int(actor._get_field(health[2])) != health[3]:
                        return None
                if self.bridge.filter_friendlies and self.bridge.is_friendly(character, actor):
                    return None
                point = aim_point(mesh, record)
                if point is None:
                    return None
                return actor, point, 0.0
            except Exception:
                return None
        return None

    @staticmethod
    def _same(left, right):
        return left is not None and right is not None and left._get_address() == right._get_address()

    def _owned(self, projectile, character, weapon_addresses, light):
        instigator = projectile.GetInstigator()
        if self._same(instigator, character):
            return True
        source = projectile.GetSource() if light else projectile.SourceActor
        return source is not None and source._get_address() in weapon_addresses

    def _light_projectiles(self, world, now):
        if now - self.last_manager_scan >= 1.0:
            from unrealsdk.unreal import WeakPointer
            self.last_manager_scan = now
            self.managers = [WeakPointer(manager) for manager in self.sdk.find_all('LightProjectileManager', exact=False)
                if not str(manager.Name).startswith('Default__') and
                manager.GetLevel().Outer._get_address() == world._get_address()]
        for ref in self.managers:
            manager = ref()
            if manager is None:
                continue
            # Use live lists only. ProjectilePool contains inactive reused objects.
            for collection in (manager.ActiveProjectiles, manager.ProjectilesWaitingBatch):
                yield from itertools.islice(collection, 512)

    def _redirect(self, projectile, target, light):
        actor, point, angle = target
        origin = xyz(projectile.Location) if light else xyz(projectile.K2_GetActorLocation())
        old_velocity = xyz(projectile.Velocity) if light else xyz(projectile.GetVelocity())
        velocity = redirected_velocity(origin, old_velocity, point)
        if velocity is None:
            return False
        value = self.sdk.make_struct('/Script/CoreUObject.Vector', X=velocity[0], Y=velocity[1], Z=velocity[2])
        if light:
            prop = projectile.Class._find_prop('Velocity')
            projectile._set_field(prop, value)
            actual = xyz(projectile._get_field(prop))
        else:
            projectile.SetVelocity(NewVelocity=value)
            actual = xyz(projectile.GetVelocity())
        if math.dist(actual, velocity) > max(0.01, math.hypot(*velocity) * 1e-5):
            raise RuntimeError('Magic bullet velocity readback failed')
        self.redirect_count += 1
        self.last_redirect = dict(projectile=str(projectile), target=str(actor), angle=angle,
            origin=origin, target_point=point, before=old_velocity, after=actual)
        return True

    def tick(self, options, distance):
        if not options & ENABLED:
            if self.world_key is not None:
                self.close()
            return
        now = time.monotonic()
        self.last_tick = now
        try:
            pc = self.get_pc(possibly_loading=True)
            character = None if pc is None else getattr(pc, 'OakCharacter', None)
            if character is None:
                self.close()
                return
            world = character.GetLevel().Outer
            if self.world_key != world._get_address():
                self.close()
                self.world_key = world._get_address()
            fov = max(1.0, min(45.0, float((options >> FOV_SHIFT) & 0x3f) or 8.0))
            target = self._target(pc, character, fov, distance)
            weapons = {slot.Weapon._get_address() for slot in character.ActiveWeapons.Slots if getattr(slot, 'Weapon', None) is not None}
            active, handled = set(), set()
            for projectile in self._light_projectiles(world, now):
                if projectile is None:
                    continue
                key = (projectile._get_address(), int(projectile.SyncID), int(projectile.ClientState.CreationID))
                active.add(key)
                if key in handled:
                    continue
                handled.add(key)
                if not self._owned(projectile, character, weapons, True):
                    continue
                if key not in self.tracking and target is not None:
                    self.tracking[key] = target[0]._get_address()
                locked_target = self._tracked_head(self.tracking[key], character) if key in self.tracking else None
                if locked_target is not None:
                    self._redirect(projectile, locked_target, True)
            if self.weapon_projectile_class is None:
                self.weapon_projectile_class = self.sdk.find_class('/Script/OakGame.WeaponProjectile')
                self.statics = self.sdk.find_class('/Script/Engine.GameplayStatics').ClassDefaultObject
            result = self.statics.GetAllActorsOfClass(WorldContextObject=pc, ActorClass=self.weapon_projectile_class, OutActors=[])
            for projectile in itertools.islice(result[-1], 256):
                if projectile is None:
                    continue
                key = (projectile._get_address(), int(projectile.InternalIndex), -1)
                active.add(key)
                if not self._owned(projectile, character, weapons, False):
                    continue
                if key not in self.tracking and target is not None:
                    self.tracking[key] = target[0]._get_address()
                locked_target = self._tracked_head(self.tracking[key], character) if key in self.tracking else None
                if locked_target is not None:
                    self._redirect(projectile, locked_target, False)
            self.tracking = {key: actor_address for key, actor_address in self.tracking.items() if key in active}
            if self.redirect_count and now - self.last_report >= 3.0:
                self.last_report = now
                target_name = target[0].Name if target is not None else 'tracked'
                self.log(f'Magic bullets redirected={self.redirect_count}; fov={fov:.0f}; target={target_name}')
        except Exception as error:
            if now - self.last_error >= 5.0:
                self.last_error = now
                self.log(f'Magic bullet update failed: {type(error).__name__}: {error}')
