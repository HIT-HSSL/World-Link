"""Offline driver metadata shared by the worker and the tool schemas."""

BUILTIN = {"midea": "Midea 美的 美居"}
# HA 2026.12.2 adapters. Only reviewed pure Python dependencies may be installed.
WHEELS = {
    "lifx": (
        "https://files.pythonhosted.org/packages/fb/14/181caa43fa2324fc1708ac31fd033a079fbebaba47858809f3f8f12b56c0/lifx_async-8.0.1-py3-none-any.whl",
        "2cce2c82ad72ccea30e19c504ebe82461cb818c9ab3c2071c0c5b8f4ba2491c4",
    ),
    "squeezebox": (
        "https://files.pythonhosted.org/packages/50/75/7d0d8db483d2c3fc277882aa6b6ea373b4e835255963e820fbba4249e8ec/pysqueezebox-0.14.0-py3-none-any.whl",
        "fbd3cc6ebf628b8baffd5e054c2c8c8c553fad7192d9a0e48abea2f37d577e70",
    ),
    "adguard": (
        "https://files.pythonhosted.org/packages/70/85/93ffb35465f2b9180038ec3b555d926c1147454e875bbd55abaf0fd39bef/adguardhome-1.0.0-py3-none-any.whl",
        "2f704bdbe8cabddd7511f8c59caf4fc2a4190744511ad3b15b33ea8320b0b788",
    ),
    "heos": (
        "https://files.pythonhosted.org/packages/ab/1e/d7da5db3b742fd98c780309921169add8c4302fff0654ab5368c37d5f2fc/pyheos-1.0.6-py3-none-any.whl",
        "8ffc8bc426da9fc8da00731f271ca2c037d791e6157778d0a0b16447b1fedf6a",
    ),
    "fully_kiosk": (
        "https://files.pythonhosted.org/packages/5c/9a/631e1dd81990f924ebba29267f63de67fbbcbfd9c59fd751142247d63b85/python_fullykiosk-0.0.17-py3-none-any.whl",
        "8b2f59b3b36e247078e59c29850a6c32eb0a1939b28403d2546b06098d5ae614",
    ),
    "govee_light_local": (
        "https://files.pythonhosted.org/packages/6b/bb/d75141da5e91ec3a18de649ea6aab729c3b1e1cfec15b541e792a6ed0cc7/govee_local_api-3.3.1-py3-none-any.whl",
        "3b0a113d383efe903bde61f9b447aaa5691052aef488d9fa3b4bb6c28c7a12c8",
    ),
    "hyperion": (
        "https://files.pythonhosted.org/packages/2a/f1/5020a011e1acc8b6193f02dcd8e20501e264d15a0fbf925174357e66321b/hyperion_py-0.7.6-py3-none-any.whl",
        "13e0304ef52b5af5a77a151d2df13a3c46a8493011c8e4790615142ee6bfc210",
    ),
    "openrgb": (
        "https://files.pythonhosted.org/packages/12/0a/703b4318b508b123303e6ee4d8998e0efa778524fd8fd497fb35692dd54f/openrgb_python-0.3.8-py3-none-any.whl",
        "6e61a92a2119c7cdab4e615302a0707cd8d8f12e3f001067a6b5fae0c5e7e7b2",
    ),
    "broadlink": (
        "https://files.pythonhosted.org/packages/83/6a/232dcee1cc71cfab11bfe772c491c908248f5e44daae8668504c2c90526e/broadlink_async-1.4.1-py3-none-any.whl",
        "8a3593e0d76202806c8fe433479ef0db00560c0654236c3388f6290f9d991638",
    ),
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
CN = ("roborock", "tuya", "huawei_lte")
INSTALLABLE = ("xiaomi_home", *WHEELS, *CN)
NAMES = {
    "fully_kiosk": "Fully Kiosk Browser 平板",
    "adguard": "AdGuard Home 广告过滤",
    "heos": "HEOS 音箱",
    "squeezebox": "Squeezebox 音响",
    **BUILTIN,
    "wled": "WLED 灯",
    "huawei_lte": "Huawei LTE 华为 路由器",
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
