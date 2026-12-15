"""QQ and personal Weixin messaging. Install world-link[im] to enable both."""

from pathlib import Path

from .adapters import QQPlatformAdapter, WeixinPlatformAdapter
from .control import IMControlCenter
from .events import DeviceEvent, DeviceEventReceipt, DeviceEventStatus
from .manager import IMConnectorManager


def messaging(
    directory: Path, *, required=None, devices_changed=None
) -> IMControlCenter:
    """Create an inactive account manager. Start it with a delivery callback."""
    return IMControlCenter(
        IMConnectorManager(()),
        (
            QQPlatformAdapter(directory, required),
            WeixinPlatformAdapter(directory, required),
        ),
        devices_changed=devices_changed,
    )


__all__ = ("DeviceEvent", "DeviceEventReceipt", "DeviceEventStatus", "messaging")
