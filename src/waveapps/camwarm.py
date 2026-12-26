"""Start loading libcamera the moment the Camera app starts (wave-app imports this first).

Most of the Camera's start-up is loading code from the SD card: Python's modules for the app
on one side, libcamera and the camera's own setup on the other. One after the other, each
waits for the card while the CPU idles; side by side, one runs while the other waits."""
import os, threading

STATE = {}


def _run():
    try:
        import libcamera
        STATE["cm"] = libcamera.CameraManager.singleton()     # finds the camera, loads its IPA
    except BaseException as e:                                # no libcamera: the app reports it
        STATE["error"] = e


THREAD = None
if not os.environ.get("WAVE_CAMERA_FAKE"):
    os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:ERROR")
    THREAD = threading.Thread(target=_run, name="camera-warm", daemon=True)
    THREAD.start()


def manager():
    """libcamera's CameraManager, once loaded (None if it could not be)."""
    if THREAD is not None:
        THREAD.join()
    return STATE.get("cm")
