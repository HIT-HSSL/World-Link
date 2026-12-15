"""Offline driver metadata shared by the worker and the tool schemas."""

BUILTIN = {"midea": "Midea 美的 美居", "wled": "WLED 灯"}
# HA 2026.12.2 adapters. Only reviewed pure Python dependencies may be installed.
WHEELS = {
    "airgradient": (
        "https://files.pythonhosted.org/packages/41/f6/a97d3c861e010da02e5fddf54cd56e43d56d58f629b1f27655bff3d4478c/airgradient-0.11.0-py3-none-any.whl",
        "7b2c913925a6f02be248f925d3c3829dab7efb5f8cca015411e259d0f2f2ccac",
    ),
    "elgato": (
        "https://files.pythonhosted.org/packages/3e/61/e59c5e4f02ab74aeb280b637434dff3617f6363deed81cb241b6be92b026/elgato-6.1.1-py3-none-any.whl",
        "ae30496b88c1af233545d8d921500b527143a46821cae3e10a259c7326d36819",
    ),
    "nanoleaf": (
        "https://files.pythonhosted.org/packages/f1/a2/c68732771e816820ac5dd4982d5c7b55b9a2bfae3e1a508907991e9cc18f/aionanoleaf2-1.2.1-py3-none-any.whl",
        "820fcaceb438042b3cf3b450326c7a388a7b159453f81a97464f47f3c5da2815",
    ),
}
INSTALLABLE = ("xiaomi_home", *WHEELS)
NAMES = {
    **BUILTIN,
    "xiaomi_home": "Xiaomi Home 小米 米家",
    "airgradient": "AirGradient 空气质量传感器",
    "elgato": "Elgato Key Light 补光灯",
    "nanoleaf": "Nanoleaf 奇光板 灯",
    "hue": "Philips Hue 飞利浦 灯",
    "roborock": "Roborock 石头 扫地机器人",
    "ecovacs": "Ecovacs 科沃斯 扫地机器人",
    "tuya": "Tuya 涂鸦 智能家居",
    "shelly": "Shelly 继电器 开关",
    "sonos": "Sonos 音箱",
    "esphome": "ESPHome 传感器",
    "matter": "Matter",
    "tplink": "TP-Link Tapo Kasa 插座",
    "lifx": "LIFX 灯",
    "wiz": "WiZ 灯",
    "broadlink": "BroadLink 博联 红外遥控器",
    "switchbot": "SwitchBot 机械臂",
    "tradfri": "IKEA TRÅDFRI 宜家 灯",
    "govee_light_local": "Govee 灯",
    "denonavr": "Denon Marantz 天龙 功放",
    "androidtv_remote": "Android TV 电视遥控器",
    "hyperion": "Hyperion 氛围灯",
    "openrgb": "OpenRGB 灯",
    "opengarage": "OpenGarage 车库门",
}
