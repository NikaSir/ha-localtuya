"""Conservative validation of explicit LocalTuya key changes."""
import asyncio

from . import pytuya


def valid_local_key(key):
    """The supported protocols require a 16-byte Latin-1 AES key."""
    if not isinstance(key, str):
        return False
    try:
        return len(key.encode("latin1")) == 16
    except UnicodeEncodeError:
        return False


async def async_probe_local_key(host, device_id, key, protocol):
    """Verify a candidate using only a fresh local status query."""
    if not valid_local_key(key):
        return False
    interface = None
    verified = False
    try:
        interface = await pytuya.connect(host, device_id, key, float(protocol), False)
        status = await asyncio.wait_for(interface.status(), timeout=10)
        verified = isinstance(status, dict) and bool(status)
    except Exception:
        # Neither the key nor potentially sensitive exception data belongs in logs.
        verified = False
    finally:
        if interface is not None:
            try:
                await interface.close()
            except Exception:
                verified = False
    return verified
