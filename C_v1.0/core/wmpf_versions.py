# -*- coding: utf-8 -*-
"""WMPF（微信小程序框架 flue.dll）各版本偏移表 —— 由 runtime/_gen_versions.py 生成，别手改。

数据来源：evi0s/WMPFDebugger 的 frida/config/win32/addresses.<ver>.json（53 个版本），
换算是纯静态的，见生成脚本头部说明。

结构：
  VERSIONS[ver] = {
      "LoadStartHookOffset": int, "CDPFilterHookOffset": int, "CastToJsonHookOffset": int|None,
      "MiniAppConfigStructOffsets": {...},
  }

CastToJsonHookOffset 只有 2 个版本知道（上游只在最新两个版本给了），
其余版本为 None —— hook.js 会自动退回 Interceptor.attach 的旧式 CDP 过滤。
WebSocketURLStringOffset / RemoteDebugModeOffset 上游几乎都没给，
运行时由 hook.js 的 probeWsUrlField() 在现场内存里自己找（见该函数注释）。
"""

VERSIONS: dict[int, dict] = {
    11581: {
        "LoadStartHookOffset": 0x28E9190,
        "CDPFilterHookOffset": 0x38C4350,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1208, 8],
            "RemoteDebugConfigOffsets": [1160, 16],
            "SceneOffset": 488,
        },
    },
    11633: {
        "LoadStartHookOffset": 0x28F22A0,
        "CDPFilterHookOffset": 0x38D41E0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1208, 8],
            "RemoteDebugConfigOffsets": [1160, 16],
            "SceneOffset": 488,
        },
    },
    13331: {
        "LoadStartHookOffset": 0xFFC200,
        "CDPFilterHookOffset": 0x2420100,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1272, 8],
            "RemoteDebugConfigOffsets": [1224, 16],
            "SceneOffset": 488,
        },
    },
    13341: {
        "LoadStartHookOffset": 0x10009E0,
        "CDPFilterHookOffset": 0x242E8E0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1272, 8],
            "RemoteDebugConfigOffsets": [1224, 16],
            "SceneOffset": 488,
        },
    },
    13487: {
        "LoadStartHookOffset": 0xFFB600,
        "CDPFilterHookOffset": 0x241FEB0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1272, 8],
            "RemoteDebugConfigOffsets": [1224, 16],
            "SceneOffset": 488,
        },
    },
    13639: {
        "LoadStartHookOffset": 0x1000990,
        "CDPFilterHookOffset": 0x2424DE0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1272, 8],
            "RemoteDebugConfigOffsets": [1224, 16],
            "SceneOffset": 488,
        },
    },
    13655: {
        "LoadStartHookOffset": 0x100F4B0,
        "CDPFilterHookOffset": 0x244A9E0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1280, 8],
            "RemoteDebugConfigOffsets": [1232, 16],
            "SceneOffset": 488,
        },
    },
    13871: {
        "LoadStartHookOffset": 0x101F160,
        "CDPFilterHookOffset": 0x246FC40,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1360, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 488,
        },
    },
    13909: {
        "LoadStartHookOffset": 0x101F0E0,
        "CDPFilterHookOffset": 0x246FDC0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1360, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 488,
        },
    },
    14161: {
        "LoadStartHookOffset": 0x10246C0,
        "CDPFilterHookOffset": 0x24839B0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1360, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 488,
        },
    },
    14199: {
        "LoadStartHookOffset": 0x10246F0,
        "CDPFilterHookOffset": 0x24839E0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1360, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 488,
        },
    },
    14315: {
        "LoadStartHookOffset": 0x10004C0,
        "CDPFilterHookOffset": 0x2424B50,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1272, 8],
            "RemoteDebugConfigOffsets": [1224, 16],
            "SceneOffset": 488,
        },
    },
    16133: {
        "LoadStartHookOffset": 0x470FAD0,
        "CDPFilterHookOffset": 0x90FC7E0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1360, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 488,
        },
    },
    16203: {
        "LoadStartHookOffset": 0x4710890,
        "CDPFilterHookOffset": 0x90FD640,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1360, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 488,
        },
    },
    16389: {
        "LoadStartHookOffset": 0x24E4830,
        "CDPFilterHookOffset": 0x2E2A880,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1360, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 488,
        },
    },
    16467: {
        "LoadStartHookOffset": 0x24E4FD0,
        "CDPFilterHookOffset": 0x2E2CC90,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1360, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 488,
        },
    },
    16771: {
        "LoadStartHookOffset": 0x24E9130,
        "CDPFilterHookOffset": 0x2E3C470,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1360, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 488,
        },
    },
    16815: {
        "LoadStartHookOffset": 0x2509690,
        "CDPFilterHookOffset": 0x2E768D0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1416, 8],
            "RemoteDebugConfigOffsets": [1360, 16],
            "SceneOffset": 488,
        },
    },
    16965: {
        "LoadStartHookOffset": 0x2570220,
        "CDPFilterHookOffset": 0x2F844A0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1416, 8],
            "RemoteDebugConfigOffsets": [1360, 16],
            "SceneOffset": 488,
        },
    },
    17037: {
        "LoadStartHookOffset": 0x257D0A0,
        "CDPFilterHookOffset": 0x2FB2310,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1408, 8],
            "RemoteDebugConfigOffsets": [1352, 16],
            "SceneOffset": 488,
        },
    },
    17071: {
        "LoadStartHookOffset": 0x258F370,
        "CDPFilterHookOffset": 0x2FD3080,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1408, 8],
            "RemoteDebugConfigOffsets": [1352, 16],
            "SceneOffset": 488,
        },
    },
    17127: {
        "LoadStartHookOffset": 0x2590910,
        "CDPFilterHookOffset": 0x2FD4040,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1408, 8],
            "RemoteDebugConfigOffsets": [1352, 16],
            "SceneOffset": 488,
        },
    },
    18055: {
        "LoadStartHookOffset": 0x25A1040,
        "CDPFilterHookOffset": 0x30031E0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1416, 8],
            "RemoteDebugConfigOffsets": [1352, 16],
            "SceneOffset": 488,
        },
    },
    18151: {
        "LoadStartHookOffset": 0x25A2E20,
        "CDPFilterHookOffset": 0x3013D20,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1416, 8],
            "RemoteDebugConfigOffsets": [1352, 16],
            "SceneOffset": 488,
        },
    },
    18787: {
        "LoadStartHookOffset": 0x25B2870,
        "CDPFilterHookOffset": 0x3028AD0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1408, 8],
            "RemoteDebugConfigOffsets": [1344, 16],
            "SceneOffset": 488,
        },
    },
    18891: {
        "LoadStartHookOffset": 0x25B50C0,
        "CDPFilterHookOffset": 0x30245E0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1408, 8],
            "RemoteDebugConfigOffsets": [1344, 16],
            "SceneOffset": 488,
        },
    },
    18955: {
        "LoadStartHookOffset": 0x25B52C0,
        "CDPFilterHookOffset": 0x30248B0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1408, 8],
            "RemoteDebugConfigOffsets": [1344, 16],
            "SceneOffset": 488,
        },
    },
    19027: {
        "LoadStartHookOffset": 0x25B52D0,
        "CDPFilterHookOffset": 0x3024AD0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1408, 8],
            "RemoteDebugConfigOffsets": [1344, 16],
            "SceneOffset": 488,
        },
    },
    19201: {
        "LoadStartHookOffset": 0x25B5DD0,
        "CDPFilterHookOffset": 0x301B3C0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1376, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 456,
        },
    },
    19339: {
        "LoadStartHookOffset": 0x25B5DD0,
        "CDPFilterHookOffset": 0x301BA00,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1376, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 456,
        },
    },
    19459: {
        "LoadStartHookOffset": 0x25BB580,
        "CDPFilterHookOffset": 0x3022F20,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1376, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 456,
        },
    },
    19481: {
        "LoadStartHookOffset": 0x25BBA80,
        "CDPFilterHookOffset": 0x3023420,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [56, 1376, 8],
            "RemoteDebugConfigOffsets": [1312, 16],
            "SceneOffset": 456,
        },
    },
    19749: {
        "LoadStartHookOffset": 0x25E77C0,
        "CDPFilterHookOffset": 0x30ABC60,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1408, 8],
            "RemoteDebugConfigOffsets": [1344, 16],
            "SceneOffset": 456,
        },
    },
    19769: {
        "LoadStartHookOffset": 0x25E7990,
        "CDPFilterHookOffset": 0x30AC0A0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1408, 8],
            "RemoteDebugConfigOffsets": [1344, 16],
            "SceneOffset": 456,
        },
    },
    19823: {
        "LoadStartHookOffset": 0x25ED1C0,
        "CDPFilterHookOffset": 0x30B3320,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1408, 8],
            "RemoteDebugConfigOffsets": [1344, 16],
            "SceneOffset": 456,
        },
    },
    19841: {
        "LoadStartHookOffset": 0x25EC000,
        "CDPFilterHookOffset": 0x30B1B90,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1408, 8],
            "RemoteDebugConfigOffsets": [1344, 16],
            "SceneOffset": 456,
        },
    },
    19871: {
        "LoadStartHookOffset": 0x25CE150,
        "CDPFilterHookOffset": 0x30A84E0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1472, 8],
            "RemoteDebugConfigOffsets": [1408, 16],
            "SceneOffset": 456,
        },
    },
    19881: {
        "LoadStartHookOffset": 0x25CE150,
        "CDPFilterHookOffset": 0x2B8B390,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1472, 8],
            "RemoteDebugConfigOffsets": [1408, 16],
            "SceneOffset": 456,
        },
    },
    19899: {
        "LoadStartHookOffset": 0x25CEF40,
        "CDPFilterHookOffset": 0x30AA000,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1472, 8],
            "RemoteDebugConfigOffsets": [1408, 16],
            "SceneOffset": 456,
        },
    },
    19921: {
        "LoadStartHookOffset": 0x25CE330,
        "CDPFilterHookOffset": 0x30A9550,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1472, 8],
            "RemoteDebugConfigOffsets": [1408, 16],
            "SceneOffset": 456,
        },
    },
    19977: {
        "LoadStartHookOffset": 0x25D14B0,
        "CDPFilterHookOffset": 0x30B02B0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1480, 8],
            "RemoteDebugConfigOffsets": [1416, 16],
            "SceneOffset": 456,
        },
    },
    20001: {
        "LoadStartHookOffset": 0x25D1520,
        "CDPFilterHookOffset": 0x30B03A0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1480, 8],
            "RemoteDebugConfigOffsets": [1416, 16],
            "SceneOffset": 456,
        },
    },
    20005: {
        "LoadStartHookOffset": 0x25DBBE0,
        "CDPFilterHookOffset": 0x30C5D90,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1480, 8],
            "RemoteDebugConfigOffsets": [1416, 16],
            "SceneOffset": 456,
        },
    },
    20079: {
        "LoadStartHookOffset": 0x25DFB90,
        "CDPFilterHookOffset": 0x30CF310,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1480, 8],
            "RemoteDebugConfigOffsets": [1416, 16],
            "SceneOffset": 456,
        },
    },
    20089: {
        "LoadStartHookOffset": 0x25E0170,
        "CDPFilterHookOffset": 0x30CF8F0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1480, 8],
            "RemoteDebugConfigOffsets": [1416, 16],
            "SceneOffset": 456,
        },
    },
    25268: {
        "LoadStartHookOffset": 0x2A5D090,
        "CDPFilterHookOffset": 0x38E9100,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1496, 8],
            "RemoteDebugConfigOffsets": [1432, 16],
            "SceneOffset": 456,
        },
    },
    25297: {
        "LoadStartHookOffset": 0x2A5D800,
        "CDPFilterHookOffset": 0x38EA370,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1496, 8],
            "RemoteDebugConfigOffsets": [1432, 16],
            "SceneOffset": 456,
        },
    },
    25364: {
        "LoadStartHookOffset": 0x2A85700,
        "CDPFilterHookOffset": 0x391C200,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1512, 8],
            "RemoteDebugConfigOffsets": [1448, 16],
            "SceneOffset": 456,
        },
    },
    25459: {
        "LoadStartHookOffset": 0x2CDB2E0,
        "CDPFilterHookOffset": 0x396B070,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1536, 8],
            "RemoteDebugConfigOffsets": [1472, 16],
            "SceneOffset": 456,
        },
    },
    25510: {
        "LoadStartHookOffset": 0x2CE4640,
        "CDPFilterHookOffset": 0x3974FF0,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1536, 8],
            "RemoteDebugConfigOffsets": [1472, 16],
            "SceneOffset": 456,
        },
    },
    25558: {
        "LoadStartHookOffset": 0x2CE7C50,
        "CDPFilterHookOffset": 0x3978930,
        "CastToJsonHookOffset": None,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1536, 8],
            "RemoteDebugConfigOffsets": [1472, 16],
            "SceneOffset": 456,
        },
    },
    25710: {
        "LoadStartHookOffset": 0x2D45E40,
        "CDPFilterHookOffset": 0x38193E0,
        "CastToJsonHookOffset": 0xA79CF0,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1568, 8],
            "RemoteDebugConfigOffsets": [1504, 16],
            "SceneOffset": 456,
            "WebSocketURLStringOffset": 616,
            "RemoteDebugModeOffset": 724,
        },
    },
    25715: {
        "LoadStartHookOffset": 0x2D456B0,
        "CDPFilterHookOffset": 0x381C1D0,
        "CastToJsonHookOffset": 0x9EC7870,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1568, 8],
            "RemoteDebugConfigOffsets": [1504, 16],
            "SceneOffset": 456,
            "WebSocketURLStringOffset": 616,
            "RemoteDebugModeOffset": 724,
        },
    },
}


def get(version: int) -> dict | None:
    """取某版本的偏移配置（深拷贝，调用方可随意改）。"""
    import copy
    cfg = VERSIONS.get(int(version))
    return copy.deepcopy(cfg) if cfg else None


def versions() -> list[int]:
    """所有已知版本号（升序）。"""
    return sorted(VERSIONS)
