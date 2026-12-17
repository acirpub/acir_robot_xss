"""Read-only ReSpeaker USB Mic Array v2 control transfers, independent of PCM.

Register layout follows ReSpeaker's usb_4_mic_array/tuning.py and Tyro's
sound_greeting.py. Never claim the audio interface or change its firmware.
"""
import struct


class ReSpeaker:
    def __init__(self):
        try:
            import usb.core
            import usb.util
        except ImportError as exc:
            raise RuntimeError("sound_turn requires PyUSB in the robot environment") from exc
        devices = list(usb.core.find(find_all=True, idVendor=0x2886, idProduct=0x0018))
        if len(devices) != 1:
            raise RuntimeError(f"Expected one ReSpeaker 2886:0018, found {len(devices)}")
        self._device = devices[0]
        self._dispose = usb.util.dispose_resources

    def _integer(self, module, offset):
        data = self._device.ctrl_transfer(0xC0, 0, 0xC0 | offset, module, 8, timeout=200)
        if len(data) != 8:
            raise RuntimeError("Incomplete ReSpeaker control response")
        return struct.unpack("<ii", bytes(data))[0]

    def read(self):
        angle = self._integer(21, 0)
        voice = self._integer(19, 32)
        if not 0 <= angle < 360 or voice not in (0, 1):
            raise RuntimeError("Invalid ReSpeaker DOA/VAD")
        return float(angle), bool(voice)

    def close(self):
        self._dispose(self._device)
