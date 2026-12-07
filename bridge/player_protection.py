"""Reversible local-player damage protection applied on the game thread."""
import math
import time


MAX_CURRENCY_INCREMENT = (1 << 32) - 1
PROJECTILE_SPEED_SHIFT = 8
WEAPON_NO_CHARGE = 0x80


def projectile_speed_scale(features):
    code = (features >> PROJECTILE_SPEED_SHIFT) & 0xffff
    return 1.0 if not code else max(0.1, min(code / 100.0, 5.0))


class PlayerProtection:
    def __init__(self, get_pc, log):
        self.get_pc = get_pc
        self.log = log
        self.pawn_ref = None
        self.pawn_key = None
        self.saved_can_damage = None
        self.saved_resources = {}
        self.unavailable_resources = set()
        self.logged_refills = set()
        self.saved_weapon = {}
        self.saved_behaviors = {}
        self.saved_player_fields = {}
        self.unavailable_weapon = set()
        self.damage_statics = None
        self.action_skill_functions = None
        self.inventory_functions = None
        self.logged_player_features = set()
        self.logged_player_values = {}
        self.jump_height_scale = 1.0
        self.jump_event_seen = False
        self.player_features = 0
        self.experience_multiplier = 1
        self.experience_server_points = {}
        self.experience_applied_points = {}
        self.experience_state_key = None
        self.experience_adjusting = False
        self.experience_error_logged = False
        self.jump_pre_registered = False
        self.jump_post_registered = False
        self.jump_hook_path = '/Script/Engine.Character:Jump'
        self.jump_goal_probe_logged = False
        self.logged_behavior_values = {}
        self.logged_behavior_inventory = set()
        self.options = 0
        self.reload_hook_path = '/Script/OakGame.OakWeapon:ClientConsumeAmmo'
        self.reload_hook_id = 'bl4_borderlands_esp_no_reload'
        self.reload_hook_registered = False
        self.no_reload_enabled = False
        self.logged_currency_types = set()
        self.pending_currency_edits = {}
        self.pending_waypoint = None
        self.saved_movement_mode = None
        self.saved_actor_collision = None
        try:
            from unrealsdk.hooks import Type, add_hook, has_hook
            add_hook(self.reload_hook_path, Type.PRE, self.reload_hook_id, self._block_local_ammo_consume)
            self.reload_hook_registered = has_hook(self.reload_hook_path, Type.PRE, self.reload_hook_id)
            self.log(f'No-reload hook registered={self.reload_hook_registered}: {self.reload_hook_path}')
            self.jump_pre_id = 'bl4_borderlands_esp_infinite_jump_pre'
            self.jump_post_id = 'bl4_borderlands_esp_jump_height_post'
            add_hook(self.jump_hook_path, Type.PRE, self.jump_pre_id, self._before_jump)
            self.jump_pre_registered = has_hook(self.jump_hook_path, Type.PRE, self.jump_pre_id)
            add_hook(self.jump_hook_path, Type.POST_UNCONDITIONAL, self.jump_post_id, self._after_jump)
            self.jump_post_registered = has_hook(self.jump_hook_path, Type.POST_UNCONDITIONAL, self.jump_post_id)
            self.log(f'Jump input hooks registered={self.jump_pre_registered}/{self.jump_post_registered}: {self.jump_hook_path}')
        except Exception as error:
            self.log(f'No-reload hook unavailable: {error}')

    def _currency_manager(self):
        pc = self.get_pc(possibly_loading=True)
        if pc is None:
            return None, None, None
        manager_prop = pc.Class._find_prop('CurrencyManager')
        manager = pc._get_field(manager_prop)
        if manager is None:
            return pc, None, None
        currencies_prop = manager.Class._find_prop('currencies')
        currencies = manager._get_field(currencies_prop)
        return pc, manager, (currencies_prop, currencies)

    def inventory_snapshot(self):
        values = [0, 0]
        available = 0
        pc, manager, currency_data = self._currency_manager()
        if pc is None or manager is None or currency_data is None:
            return values, available
        currencies_prop, currencies = currency_data
        amount_prop = currencies_prop.Inner.Struct._find_prop('Amount')
        for currency in currencies:
            token_name = str(currency.type.Name)
            amount = int(currency._get_field(amount_prop))
            if token_name not in self.logged_currency_types:
                self.logged_currency_types.add(token_name)
                self.log(f'Player currency token discovered: {token_name}; amount={amount}')
            normalized = token_name.casefold()
            slot = 0 if normalized == 'cash' else 1 if normalized == 'eridium' else None
            if slot is None or available & (1 << slot):
                continue
            if amount >= 0:
                values[slot] = amount
                available |= 1 << slot
        now = time.monotonic()
        for slot, (expected, started, token_name) in list(self.pending_currency_edits.items()):
            if available & (1 << slot) and values[slot] == expected:
                self.log(f'Inventory currency server update confirmed: token={token_name}; amount={expected}')
                del self.pending_currency_edits[slot]
            elif now - started > 10.0:
                self.log(f'Inventory currency server update not confirmed: token={token_name}; '
                         f'requested={expected}; observed={values[slot] if available & (1 << slot) else "unavailable"}')
                del self.pending_currency_edits[slot]
        return values, available

    def add_currency(self, slot, amount):
        if slot < 0 or slot >= 2 or amount <= 0 or amount > MAX_CURRENCY_INCREMENT:
            raise ValueError('Currency increment must be between 1 and 4294967295')
        pc, manager, currency_data = self._currency_manager()
        if pc is None or manager is None or currency_data is None:
            raise RuntimeError('Player currency manager is unavailable')
        currencies_prop, currencies = currency_data
        struct = currencies_prop.Inner.Struct
        type_prop = struct._find_prop('type')
        amount_prop = struct._find_prop('Amount')
        token_name = 'Cash' if slot == 0 else 'eridium'
        matches = [currency for currency in currencies
                   if str(currency._get_field(type_prop).Name).casefold() == token_name.casefold()]
        if len(matches) != 1:
            raise RuntimeError(f'Expected one SDK currency entry for {token_name}, found {len(matches)}')
        currency = matches[0]
        token = currency._get_field(type_prop)
        current = int(currency._get_field(amount_prop))
        expected = current + amount
        pc.Server_AddCurrency(**{'type': token, 'Amount': amount})
        self.pending_currency_edits[slot] = (expected, time.monotonic(), token_name)
        self.log(f'Currency increment RPC sent: method=Server_AddCurrency; token={token_name}; '
                 f'before={current}; increment={amount}; expected={expected}')
        return True

    def _block_local_ammo_consume(self, weapon, _args, _ret, _func):
        if not self.no_reload_enabled or self.pawn_key is None:
            return None
        try:
            owner = weapon.WeaponUser
            if owner is not None and owner._get_address() == self.pawn_key:
                from unrealsdk.hooks import Block
                return Block
        except Exception:
            return None
        return None

    def _experience_snapshot(self):
        pc = self.get_pc(possibly_loading=True)
        player_state = None if pc is None else getattr(pc, 'PlayerState', None)
        if player_state is None:
            return None
        prop = player_state.Class._find_prop('ExperienceState')
        state_struct = prop.Inner.Struct
        if str(state_struct.Name) != 'PlayerExperienceState':
            raise RuntimeError('Unrecognized PlayerExperienceState layout')
        states = player_state._get_field(prop)
        points_prop = state_struct._find_prop('ExperiencePoints')
        id_prop = state_struct._find_prop('ExperienceId')
        return player_state, prop, points_prop, id_prop, {
            str(row._get_field(id_prop)): int(row._get_field(points_prop)) for row in states
        }

    def _capture_experience_baseline(self):
        try:
            snapshot = self._experience_snapshot()
            if snapshot is None:
                return
            player_state, _prop, _points_prop, _id_prop, points = snapshot
            self.experience_state_key = player_state._get_address()
            self.experience_server_points = points
            self.experience_applied_points.clear()
        except Exception as error:
            if not self.experience_error_logged:
                self.experience_error_logged = True
                self.log(f'Experience multiplier baseline failed: {type(error).__name__}: {error}')

    def _apply_experience_multiplier(self):
        if self.experience_multiplier <= 1 or self.experience_adjusting:
            return
        try:
            snapshot = self._experience_snapshot()
            if snapshot is None:
                return
            player_state, prop, points_prop, id_prop, current_points = snapshot
            state_key = player_state._get_address()
            if self.experience_state_key != state_key:
                self.experience_state_key = state_key
                self.experience_server_points = dict(current_points)
                self.experience_applied_points.clear()
                return

            rows = player_state._get_field(prop)
            changed = False
            total_extra = 0
            changed_entries = 0
            for row in rows:
                experience_id = str(row._get_field(id_prop))
                current = int(row._get_field(points_prop))
                baseline = self.experience_server_points.get(experience_id, current)
                if self.experience_applied_points.get(experience_id) == current:
                    continue
                gained = current - baseline
                if gained <= 0:
                    self.experience_server_points[experience_id] = current
                    self.experience_applied_points.pop(experience_id, None)
                    continue

                try:
                    authoritative = bool(player_state.HasAuthority())
                except Exception:
                    authoritative = False
                target = min((1 << 64) - 1, current + gained * (self.experience_multiplier - 1))
                if target == current:
                    self.experience_server_points[experience_id] = current
                    continue
                row._set_field(points_prop, target)
                self.experience_server_points[experience_id] = target if authoritative else current
                self.experience_applied_points[experience_id] = target
                changed = True
                total_extra += target - current
                changed_entries += 1

            if changed:
                self.experience_adjusting = True
                try:
                    player_state._set_field(prop, rows)
                    player_state.OnRep_ExperienceState()
                finally:
                    self.experience_adjusting = False
                self.log(f'Experience multiplier applied={self.experience_multiplier}x; extra={total_extra}; experience_types={changed_entries}')
        except Exception as error:
            if not self.experience_error_logged:
                self.experience_error_logged = True
                self.log(f'Experience multiplier adjustment failed: {type(error).__name__}: {error}')

    def _before_jump(self, character, _args, _ret, _func):
        if self.pawn_key is None or self._object_key(character) != self.pawn_key:
            return None
        try:
            movement = character.OakCharacterMovement
            if self.player_features & 0x01:
                for owner, name in ((character, 'JumpCurrentCount'),
                                    (character, 'JumpCurrentCountPreJump'),
                                    (movement, 'JumpedCount')):
                    prop = owner.Class._find_prop(name)
                    owner._set_field(prop, 0)
                cost_prop = movement.Class._find_prop('VaultPowerCost_DoubleJump')
                cost = movement._get_field(cost_prop)
                for field_name in ('Value', 'BaseValue'):
                    value_prop = cost_prop.Struct._find_prop(field_name)
                    if float(cost._get_field(value_prop)) != 0.0:
                        cost._set_field(value_prop, 0.0)
        except Exception as error:
            self.log(f'Jump input adjustment failed: {error}')
        return None

    def _after_jump(self, character, _args, _ret, _func):
        if self.jump_goal_probe_logged or self._object_key(character) != self.pawn_key:
            return None
        try:
            movement = character.OakCharacterMovement
            jump_type = movement.GetCurrentJumpType()
            goal = movement.GetJumpGoalForJumpType(JumpType=jump_type)
            import unrealsdk
            strings = unrealsdk.find_class('/Script/Engine.KismetStringLibrary').ClassDefaultObject
            goal_text = strings.Conv_GbxDefPtrToString(**{'def': goal})
            self.log(f'Active jump goal: type={jump_type!r}; def={goal_text}; wrapper={goal!r}; wrapper_type={type(goal).__name__}')
            self.jump_goal_probe_logged = True
        except Exception as error:
            self.log(f'Jump goal probe failed: {error}')
        return None

    def teleport_to_current_marker(self):
        pc = self.get_pc(possibly_loading=True)
        pawn = None if pc is None else pc.Pawn
        player_state = None if pc is None else pc.PlayerState
        if pawn is None or player_state is None:
            self.log('Waypoint teleport skipped: no active player')
            return False

        pin_prop = player_state.Class._find_prop('DiscoveryPinningState')
        if (type(pin_prop).__name__ != 'ZStructProperty' or
                str(pin_prop.Struct.Name) != 'GbxDiscoveryPinningState'):
            raise RuntimeError('SDK DiscoveryPinningState does not match GbxDiscoveryPinningState')
        current_world = pawn.GetLevel().Outer
        current_world_name = str(current_world.Name).casefold()
        state = player_state._get_field(pin_prop)
        current_markers = [pin for pin in state.PinnedDatas
                           if int(pin.pintype) == 1 and
                           str(pin.PinnedCustomWaypointWorldName).casefold() == current_world_name]
        if len(current_markers) != 1:
            self.log(f'Waypoint teleport skipped: expected one current-world custom marker, found {len(current_markers)}')
            return False

        marker = current_markers[0].PinnedCustomWaypointLocation
        location = (float(marker.X), float(marker.Y), float(marker.Z))
        if not all(math.isfinite(value) for value in location):
            self.log('Waypoint teleport skipped: marker location is not finite')
            return False
        return self._queue_waypoint(pc, pawn, current_world, location)

    def _queue_waypoint(self, pc, pawn, current_world, location):
        self._clear_waypoint()
        import unrealsdk
        source_actor = None
        try:
            source_location = unrealsdk.make_struct('/Script/CoreUObject.Vector',
                X=location[0], Y=location[1], Z=float(pawn.K2_GetActorLocation().Z))
            identity = unrealsdk.make_struct('/Script/CoreUObject.Transform',
                Rotation=unrealsdk.make_struct('/Script/CoreUObject.Quat', X=0.0, Y=0.0, Z=0.0, W=1.0),
                Translation=source_location,
                Scale3D=unrealsdk.make_struct('/Script/CoreUObject.Vector', X=1.0, Y=1.0, Z=1.0))
            statics = unrealsdk.find_class('/Script/Engine.GameplayStatics').ClassDefaultObject
            source_actor = statics.BeginDeferredActorSpawnFromClass(WorldContextObject=pc,
                ActorClass=unrealsdk.find_class('/Script/Engine.Actor'), SpawnTransform=identity,
                CollisionHandlingOverride=1, owner=None, TransformScaleMethod=0)
            if isinstance(source_actor, tuple):
                source_actor = source_actor[0]
            if source_actor is None:
                raise RuntimeError('Could not create waypoint streaming source')
            source_actor = statics.FinishSpawningActor(Actor=source_actor, SpawnTransform=identity,
                TransformScaleMethod=0)
            if isinstance(source_actor, tuple):
                source_actor = source_actor[0]
            source_actor.SetLifeSpan(InLifespan=20.0)
            source_actor.AddComponentByClass(Class=unrealsdk.find_class('/Script/Engine.SceneComponent'),
                bManualAttachment=False, RelativeTransform=identity, bDeferredFinish=False)
            source_actor.K2_SetActorLocation(NewLocation=source_location, bSweep=False,
                SweepHitResult=unrealsdk.make_struct('/Script/Engine.HitResult'), bTeleport=True)
            actual_source = source_actor.K2_GetActorLocation()
            if math.dist((actual_source.X, actual_source.Y, actual_source.Z),
                         (source_location.X, source_location.Y, source_location.Z)) > 1.0:
                raise RuntimeError('Waypoint streaming source location was not applied')
            source_class = unrealsdk.find_class('/Script/Engine.WorldPartitionStreamingSourceComponent')
            source = source_actor.AddComponentByClass(Class=source_class, bManualAttachment=False,
                RelativeTransform=identity, bDeferredFinish=False)
            if isinstance(source, tuple):
                source = source[0]
            state_enum = source_class._find_prop('TargetState').Enum._as_py()
            activated = next(value for name, value in state_enum.__members__.items()
                             if name.casefold() == 'activated')
            source.TargetState = activated
            source.EnableStreamingSource()
            if not source.IsStreamingSourceEnabled():
                raise RuntimeError('Waypoint streaming source did not enable')
            started = time.monotonic()
            self.pending_waypoint = dict(actor=source_actor, source=source, location=location,
                pawn=pawn._get_address(), world=current_world._get_address(), started=started,
                sample_time=started - 0.05, ground=None, phase='loading', origin=pawn.K2_GetActorLocation(),
                rotation=pawn.K2_GetActorRotation())
        except Exception:
            if source_actor is not None:
                source_actor.K2_DestroyActor()
            raise
        self.log(f'Waypoint teleport queued: marker={location}; waiting for target world cells')
        return True

    def _clear_waypoint(self):
        pending = self.pending_waypoint
        self.pending_waypoint = None
        if pending is not None:
            try:
                pending['source'].DisableStreamingSource()
                pending['actor'].K2_DestroyActor()
            except Exception as error:
                self.log(f'Waypoint streaming cleanup failed: {error}')

    def _poll_waypoint(self):
        pending = self.pending_waypoint
        if pending is None:
            return
        now = time.monotonic()
        pc = self.get_pc(possibly_loading=True)
        pawn = None if pc is None else pc.Pawn
        if (pawn is None or pawn._get_address() != pending['pawn'] or
                pawn.GetLevel().Outer._get_address() != pending['world']):
            self._clear_waypoint()
            return
        if now - pending['started'] > 15.0:
            self.log('Waypoint teleport cancelled: target terrain did not become ready')
            self._clear_waypoint()
            return
        if pending['phase'] == 'arrived':
            if now - pending['arrived'] >= 1.0:
                self._clear_waypoint()
            return
        if now - pending['sample_time'] < 0.05:
            return
        pending['sample_time'] = now
        capsule = pawn.CapsuleComponent
        half_height = float(capsule.GetScaledCapsuleHalfHeight())
        radius = float(capsule.GetScaledCapsuleRadius())
        if not math.isfinite(half_height) or half_height <= 0.0 or not math.isfinite(radius) or radius <= 0.0:
            raise RuntimeError('Player capsule half-height is invalid')
        import unrealsdk
        location = pending['location']
        vector = lambda z: unrealsdk.make_struct('/Script/CoreUObject.Vector',
            X=location[0], Y=location[1], Z=z)
        transparent = unrealsdk.make_struct('/Script/CoreUObject.LinearColor', R=0.0, G=0.0, B=0.0, A=0.0)
        trace = unrealsdk.find_class('/Script/Engine.KismetSystemLibrary').ClassDefaultObject
        ignored_actors = [pawn]
        for _ in range(8):
            result = trace.CapsuleTraceSingleByProfile(
                WorldContextObject=pc, Start=vector(location[2] + 100000.0), End=vector(location[2] - 100000.0),
                Radius=radius, HalfHeight=half_height, ProfileName=capsule.GetCollisionProfileName(),
                bTraceComplex=False, ActorsToIgnore=ignored_actors, DrawDebugType=0,
                OutHit=unrealsdk.make_struct('/Script/Engine.HitResult'), bIgnoreSelf=True,
                TraceColor=transparent, TraceHitColor=transparent, DrawTime=0.0)
            if not isinstance(result, tuple):
                raise TypeError(f'Unexpected SDK CapsuleTraceSingleByProfile result: {result!r}')
            hit = next((value for value in reversed(result)
                        if hasattr(value, 'ImpactNormal') and hasattr(value, 'Location')), None)
            if not bool(result[0]) or hit is None or not bool(hit.bBlockingHit) or hit.Component is None:
                pending['ground'] = None
                return
            component = hit.Component
            if (component.Class._inherits(unrealsdk.find_class('/Script/Engine.StaticMeshComponent')) or
                    component.Class._inherits(unrealsdk.find_class('/Script/Landscape.LandscapeHeightfieldCollisionComponent'))):
                break
            # Overhead blocking volumes are not ground. Ignore their owner
            # only in this query and continue down to the actual surface.
            owner = component.GetOwner()
            if owner is None or any(owner._get_address() == actor._get_address() for actor in ignored_actors):
                pending['ground'] = None
                return
            ignored_actors.append(owner)
        else:
            pending['ground'] = None
            return
        if (not bool(result[0]) or hit is None or not bool(hit.bBlockingHit) or
                bool(hit.bStartPenetrating) or float(hit.ImpactNormal.Z) < 0.5):
            pending['ground'] = None
            return
        hit_location = hit.Location
        ground = (float(hit_location.X), float(hit_location.Y), float(hit_location.Z))
        component = hit.Component
        if (component is None or not all(math.isfinite(value) for value in ground) or
                not (component.Class._inherits(unrealsdk.find_class('/Script/Engine.StaticMeshComponent')) or
                     component.Class._inherits(unrealsdk.find_class('/Script/Landscape.LandscapeHeightfieldCollisionComponent')))):
            pending['ground'] = None
            return
        previous_ground = pending['ground']
        pending['ground'] = ground
        if previous_ground is None or math.dist(previous_ground, ground) > 2.0:
            return
        destination = unrealsdk.make_struct('/Script/CoreUObject.Vector',
            X=ground[0], Y=ground[1], Z=ground[2] + 5.0)
        result = pawn.K2_SetActorLocation(NewLocation=destination, bSweep=False,
            SweepHitResult=unrealsdk.make_struct('/Script/Engine.HitResult'), bTeleport=True)
        success = bool(result[0] if isinstance(result, tuple) else result)
        if success:
            movement = getattr(pawn, 'OakCharacterMovement', None)
            if movement is not None:
                movement.StopMovementImmediately()
            actual = pawn.K2_GetActorLocation()
            actual_position = (float(actual.X), float(actual.Y), float(actual.Z))
            if (not all(math.isfinite(value) for value in actual_position) or
                    math.dist(actual_position[:2], ground[:2]) > radius or actual_position[2] < ground[2] - 2.0):
                pawn.K2_TeleportTo(DestLocation=pending['origin'], DestRotation=pending['rotation'])
                self.log(f'Waypoint teleport rolled back: marker={location}; ground={ground}; '
                         f'actual={actual_position}; radius={radius}; half_height={half_height}; '
                         f'normal={hit.ImpactNormal}; impact={hit.ImpactPoint}')
                self._clear_waypoint()
                return
            pending['phase'] = 'arrived'
            pending['arrived'] = now
            self.log(f'Waypoint teleport succeeded: marker={location}; ground_z={ground[2]:.2f}; '
                     f'actual={actual_position}; target_collision_ready=True; component={component}')
        else:
            self.log(f'Waypoint teleport failed: marker={location}; verified_ground={ground}')
            self._clear_waypoint()

    def teleport_to_aimed_location(self):
        pc = self.get_pc(possibly_loading=True)
        pawn = None if pc is None else pc.Pawn
        camera = None if pc is None else pc.PlayerCameraManager
        if pawn is None or camera is None:
            self.log('Aim teleport skipped: no active player camera')
            return False

        camera_location = camera.GetCameraLocation()
        camera_rotation = camera.GetCameraRotation()
        pitch = math.radians(float(camera_rotation.Pitch))
        yaw = math.radians(float(camera_rotation.Yaw))
        origin = (float(camera_location.X), float(camera_location.Y), float(camera_location.Z))
        direction = (math.cos(pitch) * math.cos(yaw), math.cos(pitch) * math.sin(yaw), math.sin(pitch))
        if not all(math.isfinite(value) for value in (*origin, *direction)):
            self.log('Aim teleport skipped: camera view is not finite')
            return False

        import unrealsdk
        capsule = pawn.CapsuleComponent
        half_height = float(capsule.GetScaledCapsuleHalfHeight())
        radius = float(capsule.GetScaledCapsuleRadius())
        if not math.isfinite(half_height) or half_height <= 0.0 or not math.isfinite(radius) or radius <= 0.0:
            raise RuntimeError('Player capsule dimensions are invalid')
        vector = lambda xyz: unrealsdk.make_struct('/Script/CoreUObject.Vector', X=xyz[0], Y=xyz[1], Z=xyz[2])
        start = vector(origin)
        end = vector(tuple(origin[i] + direction[i] * 100000.0 for i in range(3)))
        transparent = unrealsdk.make_struct('/Script/CoreUObject.LinearColor', R=0.0, G=0.0, B=0.0, A=0.0)
        trace = unrealsdk.find_class('/Script/Engine.KismetSystemLibrary').ClassDefaultObject
        result = trace.LineTraceSingleByProfile(
            WorldContextObject=pc, Start=start, End=end, ProfileName=capsule.GetCollisionProfileName(),
            bTraceComplex=False, ActorsToIgnore=[pawn], DrawDebugType=0,
            OutHit=unrealsdk.make_struct('/Script/Engine.HitResult'), bIgnoreSelf=True,
            TraceColor=transparent, TraceHitColor=transparent, DrawTime=0.0)
        if not isinstance(result, tuple):
            raise TypeError(f'Unexpected SDK LineTraceSingleByProfile result: {result!r}')
        hit = next((value for value in reversed(result)
                    if hasattr(value, 'ImpactPoint') and hasattr(value, 'ImpactNormal')), None)
        if not bool(result[0]) or hit is None:
            self.log('Aim teleport skipped: no collision under the crosshair')
            return False
        target = (float(hit.ImpactPoint.X), float(hit.ImpactPoint.Y), float(hit.ImpactPoint.Z))
        if not all(math.isfinite(value) for value in target):
            self.log('Aim teleport skipped: crosshair hit location is not finite')
            return False

        normal = (float(hit.ImpactNormal.X), float(hit.ImpactNormal.Y), float(hit.ImpactNormal.Z))
        if not all(math.isfinite(value) for value in normal):
            self.log('Aim teleport skipped: crosshair hit normal is not finite')
            return False
        normal_length = math.sqrt(sum(value * value for value in normal))
        normal_z = normal[2] / normal_length if normal_length > 0.0 else 0.0
        destination_z = target[2]
        if normal_z >= 0.5:
            # TeleportTo expects the capsule centre, not the point under its
            # feet. Keep the aimed X/Y and clear the hit surface locally; the
            # radius/normal term also prevents sinking into sloped ground.
            destination_z += max(0.0, half_height - radius) + (radius + 5.0) / normal_z
        destination = unrealsdk.make_struct('/Script/CoreUObject.Vector',
            X=target[0], Y=target[1], Z=destination_z)
        result = pawn.K2_TeleportTo(DestLocation=destination, DestRotation=pawn.K2_GetActorRotation())
        success = bool(result[0] if isinstance(result, tuple) else result)
        self.log(f'Aim teleport {"succeeded" if success else "failed"}: target={target}; '
                 f'destination={(target[0], target[1], destination_z)}; '
                 f'normal_z={normal_z:.3f}; capsule_half_height={half_height:.2f}')
        return success

    @staticmethod
    def _object_key(obj):
        return None if obj is None else obj._get_address()

    def _restore(self):
        pawn = self.pawn_ref() if self.pawn_ref is not None else None
        if pawn is not None and self._object_key(pawn) == self.pawn_key:
            self._set_noclip(pawn, False)
            self._restore_flight_mode(pawn.OakCharacterMovement)
            if self.saved_can_damage is not None:
                prop, original = self.saved_can_damage
                try:
                    if not bool(pawn._get_field(prop)):
                        pawn._set_field(prop, original)
                except Exception as error:
                    self.log(f'Player damageability restore failed: {error}')
            for entry, current, value_prop, base_prop, value, base_value, locked_value, locked_base in self.saved_resources.values():
                try:
                    if float(current._get_field(value_prop)) == locked_value and float(current._get_field(base_prop)) == locked_base:
                        current._set_field(value_prop, value)
                        current._set_field(base_prop, base_value)
                except Exception as error:
                    self.log(f'Player resource restore failed: {error}')
            for key, saved in self.saved_weapon.items():
                if key == 'ammo':
                    wrapped, prop, _, original, _, locked, _ = saved
                    try:
                        if bool(wrapped._get_field(prop)) == locked:
                            wrapped._set_field(prop, original)
                    except Exception as error:
                        self.log(f'Weapon ammo-lock restore failed: {error}')
                    continue
                wrapped, value_prop, base_prop, value, base_value, locked_value, locked_base = saved
                try:
                    if float(wrapped._get_field(value_prop)) == locked_value and float(wrapped._get_field(base_prop)) == locked_base:
                        wrapped._set_field(value_prop, value)
                        wrapped._set_field(base_prop, base_value)
                except Exception as error:
                    self.log(f'Weapon attribute restore failed: {error}')
        self._restore_behaviors()
        self._restore_player_fields()
        self.jump_event_seen = False
        if self.options:
            self.log('Player protection restored')
        self.pawn_ref = None
        self.pawn_key = None
        self.saved_can_damage = None
        self.saved_resources.clear()
        self.unavailable_resources.clear()
        self.logged_refills.clear()
        self.saved_weapon.clear()
        self.unavailable_weapon.clear()
        self.options = 0
        self.no_reload_enabled = False
        self.saved_movement_mode = None
        self.saved_actor_collision = None

    def _set_noclip(self, pawn, enabled):
        if enabled:
            if self.saved_actor_collision is None:
                self.saved_actor_collision = bool(pawn.GetActorEnableCollision())
            if bool(pawn.GetActorEnableCollision()):
                pawn.SetActorEnableCollision(bNewActorEnableCollision=False)
            if bool(pawn.GetActorEnableCollision()):
                raise RuntimeError('Noclip collision readback failed')
        elif self.saved_actor_collision is not None:
            original = self.saved_actor_collision
            pawn.SetActorEnableCollision(bNewActorEnableCollision=original)
            if bool(pawn.GetActorEnableCollision()) != original:
                raise RuntimeError('Noclip collision restore readback failed')
            self.saved_actor_collision = None
            movement = getattr(pawn, 'OakCharacterMovement', None)
            if movement is not None:
                movement.bForceNextFloorCheck = True

    def _restore_flight_mode(self, movement):
        original = self.saved_movement_mode
        if original is None:
            return
        if movement is None:
            self.saved_movement_mode = None
            return
        try:
            if int(movement.MovementMode) == 5:
                movement.SetMovementMode(NewMovementMode=original, NewCustomMode=0)
                movement.bForceNextFloorCheck = True
                if int(movement.MovementMode) != original:
                    raise RuntimeError('Movement mode restore readback failed')
            self.saved_movement_mode = None
            self.log(f'Flight mode restored: movement_mode={original}')
        except Exception as error:
            self.log(f'Flight mode restore failed: {error}')

    def _set_flight_mode(self, movement, enabled):
        if not enabled:
            self._restore_flight_mode(movement)
            return
        if movement is None:
            return
        if self.saved_movement_mode is None:
            self.saved_movement_mode = int(movement.MovementMode)
        if int(movement.MovementMode) != 5:
            movement.StopMovementImmediately()
            movement.SetMovementMode(NewMovementMode=5, NewCustomMode=0)
            movement.bForceNextFloorCheck = True
            if int(movement.MovementMode) != 5:
                raise RuntimeError('Flight mode readback failed')
            self.log('Flight mode enabled: movement_mode=MOVE_Flying')

    def tick(self, options, player_settings=(0, 1.0, 1.0, 1.0)):
        if self.pending_waypoint is not None:
            try:
                self._poll_waypoint()
            except Exception as error:
                self.log(f'Waypoint teleport cancelled: {type(error).__name__}: {error}')
                self._clear_waypoint()
        options &= 0x00ffffff
        features, move_speed, player_time, jump_height = player_settings
        movement_active = (features != 0 or abs(move_speed - 1.0) > 1e-5 or
                           abs(player_time - 1.0) > 1e-5 or abs(jump_height - 1.0) > 1e-5)
        if (not options and not movement_active and not self.saved_player_fields and
                self.saved_movement_mode is None and self.saved_actor_collision is None):
            self._restore()
            return
        pc = self.get_pc(possibly_loading=True)
        pawn = None if pc is None else pc.Pawn
        key = self._object_key(pawn)
        if key is None:
            self._restore()
            return
        if key != self.pawn_key:
            self._restore()
            from unrealsdk.unreal import WeakPointer
            self.pawn_ref = WeakPointer(pawn)
            self.pawn_key = key
        self.no_reload_enabled = bool(options & 0x10)

        if options & 0x1:
            prop = pawn.Class._find_prop('bCanBeDamaged')
            if type(prop).__name__ != 'ZBoolProperty' or int(prop.ElementSize) != 1:
                raise RuntimeError('Unrecognized player damageability property')
            if self.saved_can_damage is None:
                self.saved_can_damage = (prop, bool(pawn._get_field(prop)))
            if bool(pawn._get_field(prop)):
                pawn._set_field(prop, False)
            if bool(pawn._get_field(prop)):
                raise RuntimeError('GodMode damageability readback failed')
        elif self.saved_can_damage is not None:
            prop, original = self.saved_can_damage
            if not bool(pawn._get_field(prop)):
                pawn._set_field(prop, original)
            self.saved_can_damage = None

        resource_options = options & 0x6
        if resource_options:
            self._lock_resources(pawn, resource_options)
        else:
            self._restore_resources()

        if pc is not None and (options & 0x00fffff8 or self.saved_weapon):
            self._apply_weapon_options(pc, pawn, options)
        bullet_speed = projectile_speed_scale(features)
        no_charge = bool(features & WEAPON_NO_CHARGE)
        if pc is not None and (options & 0x00fffff8 or bullet_speed != 1.0 or no_charge or self.saved_behaviors):
            self._apply_behavior_options(pawn, options, bullet_speed, no_charge=no_charge)
        self._apply_player_settings(pawn, player_settings)

        if options != self.options:
            self.log(f'Player protection active: options=0x{options:x}')
        self.options = options

    def _restore_resources(self):
        for entry, current, value_prop, base_prop, value, base_value, locked_value, locked_base in self.saved_resources.values():
            try:
                if float(current._get_field(value_prop)) == locked_value and float(current._get_field(base_prop)) == locked_base:
                    current._set_field(value_prop, value)
                    current._set_field(base_prop, base_value)
            except Exception as error:
                self.log(f'Player resource restore failed: {error}')
        self.saved_resources.clear()
        self.unavailable_resources.clear()

    def _restore_behaviors(self):
        for saved in self.saved_behaviors.values():
            owner, prop, original = saved[:3]
            try:
                if len(saved) == 3:
                    owner._set_field(prop, original)
                else:
                    _, wrapped, value_prop, base_prop, value, base, locked_value, locked_base = saved
                    if self._same_float(wrapped._get_field(value_prop), locked_value):
                        wrapped._set_field(value_prop, value)
                    if self._same_float(wrapped._get_field(base_prop), locked_base):
                        wrapped._set_field(base_prop, base)
            except Exception as error:
                self.log(f'Weapon behavior restore failed: {error}')
        self.saved_behaviors.clear()

    def _lock_behavior_attribute(self, behavior, name, target, scale=False):
        prop = behavior.Class._find_prop(name)
        if str(prop.Struct.Name) not in ('GbxAttributeFloat', 'GbxAttributeInteger'):
            raise RuntimeError(f'Unrecognized weapon behavior attribute: {name}')
        wrapped = behavior._get_field(prop)
        value_prop = prop.Struct._find_prop('Value')
        base_prop = prop.Struct._find_prop('BaseValue')
        value = wrapped._get_field(value_prop)
        base = wrapped._get_field(base_prop)
        key = (behavior._get_address(), name)
        if key not in self.saved_behaviors:
            self.saved_behaviors[key] = (behavior, wrapped, value_prop, base_prop, value, base, target, target)
        saved = self.saved_behaviors[key]
        target_value = float(saved[4]) * target if scale else target
        target_base = float(saved[5]) * target if scale else target
        saved = (*saved[:6], target_value, target_base)
        self.saved_behaviors[key] = saved
        matches = self._same_float if str(prop.Struct.Name) == 'GbxAttributeFloat' else lambda a, b: a == b
        if not matches(value, target_value):
            wrapped._set_field(value_prop, target_value)
        if not matches(base, target_base):
            wrapped._set_field(base_prop, target_base)
        if not matches(wrapped._get_field(value_prop), target_value) or not matches(wrapped._get_field(base_prop), target_base):
            raise RuntimeError(f'Weapon behavior readback failed: {name}')
        self._log_behavior_value(behavior, name, target_value)

    @staticmethod
    def _same_float(left, right):
        return math.isclose(float(left), float(right), rel_tol=1e-6, abs_tol=1e-6)

    def _lock_behavior_scalar(self, behavior, name, target):
        prop = behavior.Class._find_prop(name)
        if type(prop).__name__ not in ('ZFloatProperty', 'ZIntProperty'):
            raise RuntimeError(f'Unrecognized weapon behavior scalar: {name}')
        key = (behavior._get_address(), name)
        current = behavior._get_field(prop)
        if key not in self.saved_behaviors:
            self.saved_behaviors[key] = (behavior, prop, current)
        behavior._set_field(prop, target)
        if behavior._get_field(prop) != target:
            raise RuntimeError(f'Weapon behavior readback failed: {name}')
        self._log_behavior_value(behavior, name, target)

    def _log_behavior_value(self, behavior, name, target):
        key = (behavior._get_address(), name)
        if self.logged_behavior_values.get(key) != target:
            self.log(f'Weapon behavior applied: {behavior.Class.Name}.{name}={target}')
            self.logged_behavior_values[key] = target

    def _apply_player_field(self, active, owner, name, target, scale=False):
        if owner is None:
            return
        prop = owner.Class._find_prop(name)
        key = (self._object_key(owner), name)
        current = owner._get_field(prop)
        saved = self.saved_player_fields.get(key)
        if hasattr(prop, 'Struct') and str(prop.Struct.Name) == 'GbxAttributeFloat':
            wrapped = current
            value_prop = prop.Struct._find_prop('Value')
            base_prop = prop.Struct._find_prop('BaseValue')
            value = float(wrapped._get_field(value_prop))
            base = float(wrapped._get_field(base_prop))
            if saved is None:
                saved = ('attribute', wrapped, value_prop, base_prop, value, base, value, base)
                self.saved_player_fields[key] = saved
            target_value = float(saved[4]) * target if scale else target
            target_base = float(saved[5]) * target if scale else target
            self.saved_player_fields[key] = (*saved[:6], target_value, target_base)
            if not self._same_float(value, target_value):
                wrapped._set_field(value_prop, target_value)
            if not self._same_float(base, target_base):
                wrapped._set_field(base_prop, target_base)
            if not self._same_float(wrapped._get_field(value_prop), target_value) or not self._same_float(wrapped._get_field(base_prop), target_base):
                raise RuntimeError(f'Player attribute readback failed: {name}')
        else:
            if saved is None:
                saved = ('scalar', owner, prop, current, current)
                self.saved_player_fields[key] = saved
            original = saved[3]
            target_value = original * target if scale else target
            self.saved_player_fields[key] = ('scalar', owner, prop, original, target_value)
            matches = self._same_float if type(prop).__name__ == 'ZFloatProperty' else lambda a, b: a == b
            if not matches(current, target_value):
                owner._set_field(prop, target_value)
            if not matches(owner._get_field(prop), target_value):
                raise RuntimeError(f'Player field readback failed: {name}')
        active.add(key)
        if self.logged_player_values.get(key) != target_value:
            self.log(f'Player field applied: {name}={target_value}')
            self.logged_player_values[key] = target_value

    def _restore_player_fields(self, active=()):
        for key, saved in tuple(self.saved_player_fields.items()):
            if key in active:
                continue
            try:
                if saved[0] == 'scalar':
                    _, owner, prop, original, locked = saved
                    current = owner._get_field(prop)
                    matches = self._same_float if type(prop).__name__ == 'ZFloatProperty' else lambda a, b: a == b
                    if matches(current, locked):
                        owner._set_field(prop, original)
                else:
                    _, wrapped, value_prop, base_prop, value, base, locked_value, locked_base = saved
                    if (self._same_float(wrapped._get_field(value_prop), locked_value) and
                            self._same_float(wrapped._get_field(base_prop), locked_base)):
                        wrapped._set_field(value_prop, value)
                        wrapped._set_field(base_prop, base)
            except Exception as error:
                self.log(f'Player field restore failed: {error}')
            self.saved_player_fields.pop(key, None)

    def _fill_charges(self, owner, current_name, maximum_name):
        current_prop = owner.Class._find_prop(current_name)
        maximum_prop = owner.Class._find_prop(maximum_name)
        maximum = owner._get_field(maximum_prop)
        value_prop = maximum_prop.Struct._find_prop('Value')
        count = int(maximum._get_field(value_prop))
        if count > 0 and int(owner._get_field(current_prop)) != count:
            owner._set_field(current_prop, count)
        if int(owner._get_field(current_prop)) != count:
            raise RuntimeError(f'Charge refill readback failed: {current_name}')

    def _apply_player_settings(self, pawn, settings):
        features, move_speed, player_time, jump_height = settings
        self.player_features = features
        new_experience_multiplier = max(1, min(50, 1 + ((features >> 24) & 0x3f)))
        if new_experience_multiplier != self.experience_multiplier:
            self.experience_multiplier = new_experience_multiplier
            self._capture_experience_baseline()
        self.jump_height_scale = jump_height
        active = set()
        movement = getattr(pawn, 'OakCharacterMovement', None)
        # Flight and collision bypass share one switch and hotkey.
        if features & 0x40:
            self._set_flight_mode(movement, True)
            self._set_noclip(pawn, True)
        else:
            self._set_noclip(pawn, False)
            self._set_flight_mode(movement, False)
        if features & 0x01:
            self._apply_player_field(active, pawn, 'JumpMaxCount', 100000)
            self._apply_player_field(active, pawn, 'JumpCurrentCount', 0)
            self._apply_player_field(active, pawn, 'JumpCurrentCountPreJump', 0)
            self._apply_player_field(active, movement, 'JumpedCount', 0)
            self._apply_player_field(active, movement, 'VaultPowerCost_DoubleJump', 0.0)
        if features & 0x02:
            self._apply_player_field(active, movement, 'bIsGlideReady', True)
            self._apply_player_field(active, movement, 'VaultPowerCost_Glide', 0.0)
        if abs(move_speed - 1.0) > 1e-5:
            self._apply_player_field(active, movement, 'MaxGroundSpeedScale', move_speed, scale=True)
            for name in ('MaxWalkSpeed', 'MaxWalkSpeedCrouched', 'MaxFlySpeed'):
                self._apply_player_field(active, movement, name, move_speed, scale=True)
        self._apply_jump_height_for_event(pawn, movement, jump_height)
        if abs(player_time - 1.0) > 1e-5:
            self._apply_player_field(active, pawn, 'CustomTimeDilation', player_time)
        self._restore_player_fields(active)
        if features & 0x0c:
            try:
                if self.action_skill_functions is None:
                    import unrealsdk
                    self.action_skill_functions = unrealsdk.find_class(
                        '/Script/OakGame.GbxSkillComponentFunctions_ActionSkill').ClassDefaultObject
                if features & 0x04:
                    self.action_skill_functions.RefillCooldown(target=pawn, Percent=1.0, RefillMode=0)
                    self._log_player_feature('skill_cooldown', 'Skill cooldown refill active')
                if features & 0x08:
                    self.action_skill_functions.RefillDuration(target=pawn, Percent=1.0, RefillMode=0)
                    self._log_player_feature('skill_duration', 'Skill duration refill active')
            except Exception as error:
                self._log_player_feature('skill_api_error', f'Skill resource API failed: {error}')
        if features & 0x10:
            try:
                grenade = pawn.GetGrenadeGadget()
                if grenade is not None:
                    self._fill_charges(grenade, 'NumberOfCharges', 'MaxNumberOfCharges')
                    self._log_player_feature('grenade', 'Grenade charges refill active')
            except Exception as error:
                self._log_player_feature('grenade_error', f'Grenade refill failed: {error}')
        if features & 0x20:
            try:
                if self.inventory_functions is None:
                    import unrealsdk
                    self.inventory_functions = unrealsdk.find_class(
                        '/Script/OakGame.OakInventoryStatics').ClassDefaultObject
                repair_kit = self.inventory_functions.GetRepairKit(User=pawn)
                if repair_kit is not None:
                    self._fill_charges(repair_kit, 'ActiveCharges', 'MaxCharges')
                    self._apply_player_field(active, repair_kit, 'cooldown', 0.0)
                    self.inventory_functions.ReduceRepairKitCooldown(
                        ContextActor=pawn, Method=0, Value=1000000.0)
                    self._log_player_feature('tool', 'Repair kit cooldown reduction active')
            except Exception as error:
                self._log_player_feature('tool_error', f'Tool refill failed: {error}')
        self._apply_experience_multiplier()

    def _apply_jump_height_for_event(self, pawn, movement, jump_height):
        try:
            mesh = getattr(pawn, 'Mesh', None)
            get_anim_instance = None if mesh is None else getattr(mesh, 'GetAnimInstance', None)
            anim_instance = None if get_anim_instance is None else get_anim_instance()
            if anim_instance is None:
                self.jump_event_seen = False
                return
            jumped_prop = anim_instance.Class._find_prop('bJumpedThisTick')
            if not bool(anim_instance._get_field(jumped_prop)):
                self.jump_event_seen = False
                return
            if self.jump_event_seen:
                return
            self.jump_event_seen = True
            if abs(jump_height - 1.0) <= 1e-5 or movement is None:
                return

            velocity_prop = movement.Class._find_prop('Velocity')
            velocity = movement._get_field(velocity_prop)
            z_prop = velocity_prop.Struct._find_prop('Z')
            current_z = float(velocity._get_field(z_prop))
            if not math.isfinite(current_z) or current_z <= 0.0:
                return
            target_z = current_z * math.sqrt(jump_height)
            velocity._set_field(z_prop, target_z)
            if not self._same_float(velocity._get_field(z_prop), target_z):
                raise RuntimeError('Jump velocity readback failed')
            self.log(f'Jump height applied: scale={jump_height:.3f}; velocity_z={current_z:.3f}->{target_z:.3f}')
        except Exception as error:
            self._log_player_feature('jump_height_error', f'Jump height adjustment failed: {error}')

    def _log_player_feature(self, key, message):
        if key not in self.logged_player_features:
            self.logged_player_features.add(key)
            self.log(message)

    def _apply_behavior_options(self, pawn, options, bullet_speed=1.0, no_charge=False):
        no_reload = bool(options & 0x10)
        no_spread = bool(options & 0x20)
        no_recoil = bool(options & 0x40)
        rate_code = (options >> 16) & 0xff
        rate = 1.0 if not rate_code else 0.5 + ((rate_code - 1) / 254.0) * 2.5
        active = set()
        discovered = []
        for slot in pawn.ActiveWeapons.Slots:
            weapon = getattr(slot, 'Weapon', None)
            if weapon is None:
                continue
            for behavior in weapon.behaviors:
                class_name = str(behavior.Class.Name)
                discovered.append(class_name)
                if no_charge and class_name in ('WeaponBehavior_Charge', 'WeaponBehavior_OrderCharge'):
                    # Keep a finite duration for charge-progress division in the game.
                    for name, value in (('ChargeTime', 0.001), ('FirstChargeDelay', 0.0)):
                        active.add((behavior._get_address(), name))
                        self._lock_behavior_attribute(behavior, name, value)
                if (class_name in ('WeaponBehavior_FireProjectile', 'WeaponBehavior_OrderFireProjectile') and
                        bullet_speed != 1.0):
                    active.add((behavior._get_address(), 'ProjectileSpeedScale'))
                    self._lock_behavior_attribute(behavior, 'ProjectileSpeedScale', bullet_speed, scale=True)
                if class_name not in ('WeaponBehavior_Fire', 'WeaponBehavior_FireProjectile',
                                      'WeaponBehavior_FireBeam', 'WeaponBehavior_OakFire'):
                    continue
                address = behavior._get_address()
                if no_reload:
                    active.add((address, 'ShotAmmoCost'))
                    self._lock_behavior_attribute(behavior, 'ShotAmmoCost', 0)
                if no_spread:
                    active.add((address, 'spread'))
                    active.add((address, 'accuracyimpulse'))
                    self._lock_behavior_attribute(behavior, 'spread', 0.0)
                    self._lock_behavior_attribute(behavior, 'accuracyimpulse', 0.0)
                if no_recoil:
                    active.add((address, 'RecoilScaleX'))
                    active.add((address, 'RecoilScaleY'))
                    active.add((address, 'RecoilScale'))
                    self._lock_behavior_scalar(behavior, 'RecoilScaleX', 0.0)
                    self._lock_behavior_scalar(behavior, 'RecoilScaleY', 0.0)
                    self._lock_behavior_attribute(behavior, 'RecoilScale', 0.0)
                if rate_code:
                    active.add((address, 'firerate'))
                    key = (address, 'firerate')
                    saved = self.saved_behaviors.get(key)
                    if saved is None:
                        prop = behavior.Class._find_prop('firerate')
                        wrapped = behavior._get_field(prop)
                        value_prop = prop.Struct._find_prop('Value')
                        base_prop = prop.Struct._find_prop('BaseValue')
                        original = float(wrapped._get_field(value_prop))
                        base = float(wrapped._get_field(base_prop))
                        self.saved_behaviors[key] = (behavior, wrapped, value_prop, base_prop,
                                                     original, base, original * rate, base * rate)
                    else:
                        original, base = float(saved[4]), float(saved[5])
                    self._lock_behavior_attribute(behavior, 'firerate', original * rate)
        inventory_key = (self.pawn_key, tuple(discovered))
        if inventory_key not in self.logged_behavior_inventory:
            self.log('Weapon behavior inventory: ' + (', '.join(discovered) if discovered else 'no active fire behavior'))
            self.logged_behavior_inventory.add(inventory_key)
        for key in tuple(self.saved_behaviors):
            if key not in active:
                saved = self.saved_behaviors.pop(key)
                if len(saved) == 3:
                    owner, prop, original = saved
                    owner._set_field(prop, original)
                else:
                    _, wrapped, value_prop, base_prop, value, base, locked, locked_base = saved
                    if self._same_float(wrapped._get_field(value_prop), locked):
                        wrapped._set_field(value_prop, value)
                    if self._same_float(wrapped._get_field(base_prop), locked_base):
                        wrapped._set_field(base_prop, base)

    def _apply_weapon_options(self, pc, pawn, options):
        ammo_enabled = bool(options & 0x8)
        ammo_prop = pc.Class._find_prop('InfiniteAmmoLock')
        lock_prop = ammo_prop.Struct._find_prop('bLocked')
        if type(lock_prop).__name__ != 'ZBoolProperty':
            raise RuntimeError('Unrecognized infinite ammo lock')
        ammo_lock = pc._get_field(ammo_prop)
        if ammo_enabled:
            if 'ammo' not in self.saved_weapon:
                self.saved_weapon['ammo'] = (ammo_lock, lock_prop, None,
                    bool(ammo_lock._get_field(lock_prop)), False, True, True)
            ammo_lock._set_field(lock_prop, True)
        elif 'ammo' in self.saved_weapon:
            wrapped, prop, _, original, _, locked, _ = self.saved_weapon.pop('ammo')
            if bool(wrapped._get_field(prop)) == locked:
                wrapped._set_field(prop, original)


        player_damage_prop = pawn.Class._find_prop('DamageCauserData')
        if str(player_damage_prop.Struct.Name) != 'OakDamageCauserData':
            raise RuntimeError('Unrecognized player damage causer data')
        damage = pawn._get_field(player_damage_prop)
        if options & 0x80:
            self._lock_attribute(damage, player_damage_prop.Struct, 'DefaultCriticalHitChance', 1.0, 'critical')
        elif 'critical' in self.saved_weapon:
            self._restore_attribute('critical')
        if options & 0x100:
            self._lock_attribute(damage, player_damage_prop.Struct, 'DamageDealtMultiplier', 1000000.0, 'one_shot')
        elif 'one_shot' in self.saved_weapon:
            self._restore_attribute('one_shot')

    def _lock_attribute(self, owner, owner_struct, name, target, key):
        prop = owner_struct._find_prop(name)
        if str(prop.Struct.Name) != 'GbxAttributeFloat':
            raise RuntimeError(f'Unrecognized weapon attribute: {name}')
        wrapped = owner._get_field(prop)
        value_prop = prop.Struct._find_prop('Value')
        base_prop = prop.Struct._find_prop('BaseValue')
        current = float(wrapped._get_field(value_prop))
        base = float(wrapped._get_field(base_prop))
        if key not in self.saved_weapon:
            self.saved_weapon[key] = (wrapped, value_prop, base_prop, current, base, target, target)
        if current != target:
            wrapped._set_field(value_prop, target)
        if base != target:
            wrapped._set_field(base_prop, target)
        if float(wrapped._get_field(value_prop)) != target or float(wrapped._get_field(base_prop)) != target:
            raise RuntimeError(f'Weapon attribute readback failed: {name}')

    def _restore_attribute(self, key):
        wrapped, value_prop, base_prop, value, base, locked, locked_base = self.saved_weapon.pop(key)
        if float(wrapped._get_field(value_prop)) == locked and float(wrapped._get_field(base_prop)) == locked_base:
            wrapped._set_field(value_prop, value)
            wrapped._set_field(base_prop, base)

    def _lock_resources(self, pawn, options):
        health_prop = pawn.Class._find_prop('HealthState')
        if str(health_prop.Struct.Name) != 'OakCharacterHealthState':
            raise RuntimeError('Unrecognized player health state')
        states_prop = health_prop.Struct._find_prop('HealthTypeStates')
        state_type = states_prop.Inner.Struct
        health_enabled = bool(options & 0x2)
        armor_enabled = bool(options & 0x4)
        available = set()
        try:
            if self.damage_statics is None:
                import unrealsdk
                self.damage_statics = unrealsdk.find_class('/Script/GbxGame.DamageStatics').ClassDefaultObject
        except Exception as error:
            self.damage_statics = False
            self.log(f'Health pool API unavailable: {error}')
        for entry in getattr(pawn.HealthState, 'HealthTypeStates'):
            type_name = str(entry.HealthType)
            key = 'health' if 'HealthType_Player_Health_Flesh' in type_name else (
                'armor' if 'HealthType_Player_Shield_' in type_name or 'HealthType_Player_Armor' in type_name else None)
            if key is None or (key == 'health' and not health_enabled) or (key == 'armor' and not armor_enabled):
                continue
            available.add(key)
            if self.damage_statics:
                try:
                    self.damage_statics.RefillHealthPercent(
                        Context=pawn, HealthType=entry.HealthType, Percent=1.0, MaxPercent=1.0)
                    if key not in self.logged_refills:
                        self.log(f'Player {key} resource pool refill active')
                        self.logged_refills.add(key)
                    continue
                except Exception as error:
                    if key not in self.logged_refills:
                        self.log(f'Player {key} resource pool refill failed: {error}')
                        self.logged_refills.add(key)
            max_prop = state_type._find_prop('SimpleMaxHealth')
            current_prop = state_type._find_prop('SimpleCurrentHealth')
            max_value_prop = max_prop.Struct._find_prop('Value')
            max_base_prop = max_prop.Struct._find_prop('BaseValue')
            value_prop = current_prop.Struct._find_prop('Value')
            base_prop = current_prop.Struct._find_prop('BaseValue')
            maximum = getattr(entry, 'SimpleMaxHealth')
            current = getattr(entry, 'SimpleCurrentHealth')
            max_value = float(maximum._get_field(max_value_prop))
            max_base = float(maximum._get_field(max_base_prop))
            if max_value <= 0 and max_base <= 0:
                if key not in self.unavailable_resources:
                    self.unavailable_resources.add(key)
                    self.log(f'Player {key} value lock unavailable: active pool is not exposed as simple health values')
                continue
            current_value = float(current._get_field(value_prop))
            current_base = float(current._get_field(base_prop))
            saved = self.saved_resources.get(key)
            if saved is None:
                saved = (entry, current, value_prop, base_prop, current_value, current_base, max_value, max_base)
            else:
                saved = (*saved[:6], max_value, max_base)
            self.saved_resources[key] = saved
            if current_value != max_value:
                current._set_field(value_prop, max_value)
            if current_base != max_base:
                current._set_field(base_prop, max_base)
            if float(current._get_field(value_prop)) != max_value or float(current._get_field(base_prop)) != max_base:
                raise RuntimeError(f'Player {key} value lock readback failed')
        for key in tuple(self.saved_resources):
            if key not in available:
                entry, current, value_prop, base_prop, value, base_value, locked_value, locked_base = self.saved_resources.pop(key)
                try:
                    if float(current._get_field(value_prop)) == locked_value and float(current._get_field(base_prop)) == locked_base:
                        current._set_field(value_prop, value)
                        current._set_field(base_prop, base_value)
                except Exception as error:
                    self.log(f'Player resource restore failed: {error}')

    def close(self):
        self._clear_waypoint()
        self._restore()
        if self.jump_pre_registered or self.jump_post_registered:
            try:
                from unrealsdk.hooks import Type, remove_hook
                if self.jump_pre_registered:
                    remove_hook(self.jump_hook_path, Type.PRE, self.jump_pre_id)
                if self.jump_post_registered:
                    remove_hook(self.jump_hook_path, Type.POST_UNCONDITIONAL, self.jump_post_id)
            except Exception as error:
                self.log(f'Jump hook removal failed: {error}')
            self.jump_pre_registered = self.jump_post_registered = False
        if self.reload_hook_registered:
            try:
                from unrealsdk.hooks import Type, remove_hook
                remove_hook(self.reload_hook_path, Type.PRE, self.reload_hook_id)
            except Exception as error:
                self.log(f'No-reload hook removal failed: {error}')
            self.reload_hook_registered = False
        self.experience_server_points.clear()
        self.experience_applied_points.clear()
        self.experience_state_key = None
        self.experience_adjusting = False
        self.experience_multiplier = 1
