"""Apply a fresh native aim command only while the user's configured key is held."""
import ctypes
from ctypes import wintypes as w
import math
import os
import struct

COMMAND_OFFSET = (
    struct.calcsize('<6IQ6I256s')
    + struct.calcsize('<5fI') * 8192
    + struct.calcsize('<3fI64s') * 64
    + struct.calcsize('<4IfIfI')
)
COMMAND = struct.Struct('<8I')
MAGIC = 0x41455342

class AimControl:
    def __init__(self, mapping, sdk, get_pc, clock, log=lambda message: None):
        self.mapping, self.sdk, self.get_pc, self.clock = mapping, sdk, get_pc, clock
        self.last_sequence = None
        self.last_camera_stamp = None
        self.in_apply = False
        self.prepared_pc = None
        self.log = log
        self.applied = 0
        self.last_report = 0
        self.pending_camera = None
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.user.GetForegroundWindow.restype = w.HWND
        self.user.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        self.user.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self.user.GetAsyncKeyState.restype = ctypes.c_short

    def allowed_input(self, key):
        if key < 1 or key > 254 or key in (0x2d, 0x23):
            return False
        owner = w.DWORD()
        self.user.GetWindowThreadProcessId(self.user.GetForegroundWindow(), ctypes.byref(owner))
        return owner.value == os.getpid() and bool(self.user.GetAsyncKeyState(key) & 0x8000)

    def tick(self):
        if self.in_apply:
            return
        before = struct.unpack_from('<I', self.mapping, COMMAND_OFFSET + 4)[0]
        if before & 1 or before == self.last_sequence:
            return
        values = COMMAND.unpack_from(self.mapping, COMMAND_OFFSET)
        after = struct.unpack_from('<I', self.mapping, COMMAND_OFFSET + 4)[0]
        magic, sequence, active, key, timestamp, pitch_bits, yaw_bits, target = values
        if before != after or magic != MAGIC:
            return
        self.last_sequence = sequence
        camera_stamp = active >> 1
        if not active & 1 or not target or camera_stamp == self.last_camera_stamp or ((self.clock() - timestamp) & 0xffffffff) > 50 or not self.allowed_input(key):
            return
        pitch, yaw = struct.unpack('<2f', struct.pack('<2I', pitch_bits, yaw_bits))
        if not all(math.isfinite(v) and abs(v) <= 90 for v in (pitch,yaw)):
            return
        self.in_apply = True
        try:
            pc = self.get_pc(possibly_loading=True)
            if pc is None or pc.Pawn is None:
                return
            camera = pc.PlayerCameraManager
            state = camera.CameraModeState
            if state is None:
                return
            if self.prepared_pc != state._get_address():
                function = state.Class._find('SetBaseRotation')
                prop = function._find_prop('NewRotation')
                if str(prop.Struct.Name) != 'Rotator':
                    raise RuntimeError('Unexpected camera SetBaseRotation signature')
                self.prepared_pc = state._get_address()
            current = state.GetBaseRotation()
            now = self.clock()
            report = ((now - self.last_report) & 0xffffffff) >= 2000
            if report and self.pending_camera is not None:
                old_pitch, old_yaw = self.pending_camera
                pov = camera.CameraCachePrivate.POV.Rotation
                response = (math.remainder(float(pov.Pitch)-old_pitch,360), math.remainder(float(pov.Yaw)-old_yaw,360))
                self.log(f'Aim camera feedback: rotation_step=({response[0]:.4f},{response[1]:.4f})')
            rotation = self.sdk.make_struct('/Script/CoreUObject.Rotator',
                Pitch=max(-89.0, min(89.0, math.remainder(float(current.Pitch),360.0)+pitch)),
                Yaw=math.remainder(float(current.Yaw)+yaw,360.0), Roll=float(current.Roll))
            state.SetBaseRotation(NewRotation=rotation)
            self.applied += 1
            if report:
                actual = state.GetBaseRotation()
                error = max(abs(math.remainder(float(actual.Pitch)-rotation.Pitch,360)),
                            abs(math.remainder(float(actual.Yaw)-rotation.Yaw,360)))
                self.log(f'Aim camera base applied={self.applied}; readback_error={error:.6f}; delta=({pitch:.4f},{yaw:.4f})')
                pov = camera.CameraCachePrivate.POV.Rotation
                self.pending_camera = (float(pov.Pitch),float(pov.Yaw))
                self.last_report = now
            self.last_camera_stamp = camera_stamp
        finally:
            self.in_apply = False
