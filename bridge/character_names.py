"""Read the FString copied by OakCharacter's native nameplate-name getter.

Evidence is retained under native_evidence/nameplate_*.
All game memory access uses checked ReadProcessMemory. No native functions,
reflection discovery, hooks, or process writes are used by this reader.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import struct


class CharacterNames:
    # Verified from the live NameplateInfoProviderInterface entry and getter.
    INTERFACE_OFFSET = 0x3B20
    GET_NAME_SLOT = 0x10
    REP_OFFSET = 0x7F68
    CACHE_OFFSET = 0x7FC0
    PLAYER_STATE_OFFSET = 0x3B0
    MAX_CHARACTERS = 256

    def __init__(self, read_memory=None):
        self._layouts = {}
        if read_memory is not None:
            self._read_memory = read_memory
            return
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.ReadProcessMemory.argtypes = (
            wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
        )
        kernel.ReadProcessMemory.restype = wintypes.BOOL
        handle = kernel.GetCurrentProcess()

        def read(address, size):
            if not 0x10000 <= address < (1 << 47) or not 0 < size <= 4096:
                raise ValueError("Invalid nameplate memory read")
            buffer = ctypes.create_string_buffer(size)
            copied = ctypes.c_size_t()
            if (not kernel.ReadProcessMemory(handle, address, buffer, size, ctypes.byref(copied))
                    or copied.value != size):
                raise OSError("Nameplate memory no longer readable")
            return buffer.raw

        self._read_memory = read

    def _read(self, address, size):
        data = self._read_memory(address, size)
        if len(data) != size:
            raise OSError("Incomplete nameplate memory read")
        return data

    def _qword(self, address):
        return struct.unpack("<Q", self._read(address, 8))[0]

    def _layout(self, actor_address):
        vtable = self._qword(actor_address + self.INTERFACE_OFFSET)
        function = self._qword(vtable + self.GET_NAME_SLOT)
        key = (vtable, function)
        if key not in self._layouts:
            code = self._read(function, 0x43)
            # Validate the actual getter's copy branch before using its cache.
            valid = (
                code[:10] == bytes.fromhex("5657534883ec404889d6")
                and code[0x19:0x1C] == bytes.fromhex("488b81")
                and code[0x20:0x23] == bytes.fromhex("4885c0")
                and code[0x25:0x28] == bytes.fromhex("488d81")
                and code[0x35:0x38] == bytes.fromhex("4863b9")
                and code[0x3C:0x3F] == bytes.fromhex("488b99")
            )
            cache = None
            if valid:
                state_offset = self.INTERFACE_OFFSET + struct.unpack_from("<i", code, 0x1C)[0]
                cache_offset = self.INTERFACE_OFFSET + struct.unpack_from("<i", code, 0x28)[0]
                count_offset = self.INTERFACE_OFFSET + struct.unpack_from("<i", code, 0x38)[0]
                pointer_offset = self.INTERFACE_OFFSET + struct.unpack_from("<i", code, 0x3F)[0]
                if (state_offset == self.PLAYER_STATE_OFFSET
                        and cache_offset == self.CACHE_OFFSET
                        and count_offset == cache_offset + 8
                        and pointer_offset == cache_offset):
                    cache = cache_offset
            self._layouts[key] = cache
        return self._layouts[key]

    def read_cache(self, actor_address):
        """Return a stable cache snapshot only for the verified native getter."""
        identity = self._read(actor_address, 40)
        cache_offset = self._layout(actor_address)
        if cache_offset is None:
            return None
        header_address = actor_address + cache_offset
        header = self._read(header_address, 16)
        pointer, count, capacity = struct.unpack("<Qii", header)
        if not 1 < count <= self.MAX_CHARACTERS or not count <= capacity <= 1024:
            return None
        if not 0x10000 <= pointer < (1 << 47):
            return None
        raw = self._read(pointer, count * 2)
        if raw[-2:] != b"\0\0" or b"\0\0" == raw[:2]:
            return None
        text = raw[:-2].decode("utf-16-le")
        if "\0" in text or not text.strip():
            return None
        if self._read(header_address, 16) != header:
            return None
        if self._read(actor_address, 40)[12:24] != identity[12:24]:
            return None
        return text.strip()

    def read(self, actor):
        rep = actor.Class._find_prop("UXNameRepData")
        if (str(rep.Struct.Name) != "OakCharacterUINameRepData"
                or int(rep.Offset_Internal) != self.REP_OFFSET):
            return None
        state = actor.Class._find_prop("PlayerState")
        if int(state.Offset_Internal) != self.PLAYER_STATE_OFFSET:
            return None
        address = actor._get_address()
        # The player-state override follows a different native branch. The ESP
        # excludes the local player; do not substitute its character cache.
        if self._qword(address + self.PLAYER_STATE_OFFSET):
            return None
        return self.read_cache(address)
