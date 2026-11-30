"""Replace only our bridge at a game-thread callback; never unload the shared SDK."""
from __future__ import annotations
import atexit
import ctypes
import importlib.util
import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
MOD_NAMES = ("bl4_borderlands_esp", "bl4_skeleton_esp")
PATHS = ("/Script/Engine.HUD:ReceiveDrawHUD", "/Script/Engine.CameraModifier:BlueprintModifyCamera")


def log(message):
    print(f"[BorderlandsESP reload pid={os.getpid()}] {message}")


def owner_alive():
    kernel = ctypes.windll.kernel32
    kernel.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    kernel.OpenEventW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenEventW(0x100000, False, f"Local\\BL4BorderlandsESP_InjectedReady_{os.getpid()}")
    if not handle:
        return False
    kernel.CloseHandle(handle)
    return True


def replace_bridge(source, code, bridge_sources):
    import mods_base
    from unrealsdk.hooks import Type, remove_hook
    global NAME
    NAME = next((name for name in MOD_NAMES if name in sys.modules), MOD_NAMES[0])
    old = sys.modules.get(NAME)
    old_mod = getattr(old, "mod", None)
    old_removed = False
    fresh = None
    try:
        if old is not None:
            if old.bridge.in_tick:
                raise RuntimeError("Refusing to replace a running bridge callback")
            if old.bridge.stop() is False:
                raise RuntimeError("Old bridge hooks could not be removed")
            # Earlier versions dropped registration bookkeeping after a false
            # add_hook return even though the callback was installed at runtime.
            for index, path in enumerate(PATHS):
                remove_hook(path, Type.POST_UNCONDITIONAL, f"{NAME}_tick_{index}")
            atexit.unregister(old.bridge.stop)
            if old_mod is not None:
                mods_base.deregister_mod(old_mod)
                old_removed = True
        spec = importlib.util.spec_from_file_location(NAME, source)
        fresh = importlib.util.module_from_spec(spec)
        fresh.BRIDGE_SOURCES = bridge_sources
        sys.modules[NAME] = fresh
        exec(code, fresh.__dict__)
        if not fresh.bridge.hooks:
            raise RuntimeError("Replacement bridge registered no hooks")
        log(f"APPLIED version={fresh.mod.version}; old bridge stopped; new bridge registered")
    except Exception:
        if fresh is not None and hasattr(fresh, "bridge"):
            fresh.bridge.stop()
            if hasattr(fresh, "mod"):
                mods_base.deregister_mod(fresh.mod)
        if old is not None:
            sys.modules[NAME] = old
            if old_removed:
                mods_base.register_mod(old_mod)
            old.bridge.start()
            if old_mod is not None:
                old_mod.is_enabled = True
        else:
            sys.modules.pop(NAME, None)
        raise


def queue_reload():
    from unrealsdk.hooks import Type, add_hook, has_hook, remove_hook
    source = ROOT / "bridge" / "__init__.py"
    bridge_sources = globals().get("BRIDGE_SOURCES")
    if not isinstance(bridge_sources, dict) or "__init__.py" not in bridge_sources:
        raise RuntimeError("Embedded bridge sources were not provided by the DLL")
    code = compile(bridge_sources["__init__.py"], str(source), "exec")
    active_name = next((name for name in MOD_NAMES if name in sys.modules), MOD_NAMES[0])
    registrations = []
    done = False

    def callback(*_):
        nonlocal done
        if done:
            return
        old = sys.modules.get(active_name)
        if old is not None and old.bridge.in_tick:
            return
        done = True
        for path, identifier in registrations:
            remove_hook(path, Type.POST_UNCONDITIONAL, identifier)
        if not owner_alive():
            log("CANCELLED: drawing DLL already unloaded")
            return
        try:
            replace_bridge(source, code, bridge_sources)
        except Exception:
            log("FAILED: " + traceback.format_exc())

    for index, path in enumerate(PATHS):
        identifier = f"bl4_borderlands_esp_reload_{index}"
        try:
            remove_hook(path, Type.POST_UNCONDITIONAL, identifier)
            result = add_hook(path, Type.POST_UNCONDITIONAL, identifier, callback)
            registrations.append((path, identifier))
            log(f"Reload registration: {path}; add_result={result!r}; has_hook={has_hook(path, Type.POST_UNCONDITIONAL, identifier)!r}")
        except Exception:
            log("Reload hook unavailable: " + path + "\n" + traceback.format_exc())
    if not registrations:
        raise RuntimeError("No game-thread callback available to replace bridge")
    log("QUEUED: waiting for game-thread callback")


if __name__ == "__bl4_esp_reload__":
    queue_reload()
