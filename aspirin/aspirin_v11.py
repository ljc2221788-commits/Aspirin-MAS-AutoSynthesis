#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
================================================================================
MLabs MAS 智能合成器 - 阿司匹林合成自动化控制程序 v11.0（按图片端口映射重构版）
================================================================================

硬件配置（8联阀，编号 0~7，严格匹配物理端口图片）：
    0号通道：乙醇（无水乙醇，清洗用）
    1号通道：滤液（收集/转移中间体）
    2号通道：砂芯漏斗（含置顶搅拌器，核心反应/过滤容器）
    3号通道：冷水（冷去离子水，洗涤用）
    4号通道：反应瓶（反应产物）
    5号通道：盐酸（酸化沉淀用）
    6号通道：废液（废液收集）
    7号通道：饱和碳酸氢钠（碱洗除杂）

实验流程（17步完整链路）：
    (1) 系统自检与拓扑扫描
    (2) 流体动力学预处理（管路清洗排空）
    (3) 环境稳态动态校准（温度/搅拌验证）
    (4) 粗产物制备（手动加料 + 80℃/200rpm/15min 加热搅拌）
    (5) 冷水第一次洗涤（40mL冷水 + 20mL产物 + 36mL滤液×2）
    (6) 冷水第二次洗涤（10mL冷水 + 抽滤 + 60mL滤液排废）
    (7) 饱和碳酸氢钠溶解粗产物（24mL NaHCO3 + 20mL滤液×2）
    (8) 乙醇清洗砂芯漏斗（10mL乙醇 + 50s搅拌 + 抽滤）
    (9) 盐酸酸化析出产物（8mL+2mL HCl + 滤液3次洗涤）
    (10) 冷水终洗（15mL冷水最终洗涤）
    (11) 沉淀优化（温度梯度结晶：75→65→55→50℃）
    (12) 次级清洗（4循环 × 15mL + 反冲脉冲）
    (13) 收割预测（ML产率预测 + 转化率计算）
    (14) 废弃流审计与系统清理
    (15) 系统评估与报告生成
    (16) 人机交互确认（产物收集指导）
    (17) 最终停机与数据回写

化学方程式：
    C₇H₆O₃ (水杨酸, MW=138.12) + C₄H₆O₃ (乙酸酐, MW=102.09)
    ──H₂SO₄催化剂, 80℃──→
    C₉H₈O₄ (阿司匹林, MW=180.16) + CH₃COOH (乙酸）

作者: 基于 MLabs 官方文档及多版本深度融合优化
日期: 2026年6月
================================================================================
"""

import time
import json
import logging
import sys
import os
import threading
import math
import random
import hashlib
import statistics
import signal
import traceback
import uuid
import html
from datetime import datetime
from enum import IntEnum, Enum, auto
from dataclasses import dataclass, field, asdict
from typing import Optional, Callable, List, Dict, Any, Tuple
from pathlib import Path
from collections import deque, defaultdict, Counter
from contextlib import suppress

# ============================================================
# 可选依赖导入（优雅降级）
# ============================================================
try:
    import serial
    SERIAL_AVAILABLE = True
except ImportError:
    SERIAL_AVAILABLE = False

try:
    import cv2
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False

try:
    import numpy as np
except ImportError:
    np = None

try:
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.gridspec import GridSpec
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False

try:
    from sklearn.ensemble import IsolationForest
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import StandardScaler
    SKLEARN_AVAILABLE = True
except ImportError:
    SKLEARN_AVAILABLE = False

try:
    import websockets
    import asyncio
    WEBSOCKET_AVAILABLE = True
except ImportError:
    WEBSOCKET_AVAILABLE = False

# ============================================================
# MAS_v11 兼容性导入
# ============================================================
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

try:
    import MAS_v11 as MAS_LEGACY
    MAS_LEGACY_AVAILABLE = True
except ImportError as e:
    MAS_LEGACY_AVAILABLE = False
    print(f"[v11.0] 警告: 无法导入MAS_v11模块: {e}")
    print("[v11.0] 将使用内置模拟模式运行")

    class MockMAS:
        """MAS_v11 兼容模拟类"""
        def __init__(self, *args, **kwargs):
            print("[模拟模式] MAS控制器初始化")
            self.ch340_list = [None]
            self.servo = None
            self.default_ser = None
        def move_liquid(self, form, to, volume, over_air=False, over_air_volume=5):
            print(f"[模拟] 移液: {form}→{to}, {volume}mL, over_air={over_air}")
            time.sleep(0.1)
        def stir(self, ser_id=0, servo_id=20, speed=0):
            status = "开启" if speed > 0 else "关闭"
            print(f"[模拟] 置顶搅拌{status}: servo={servo_id}, speed={speed}")
            time.sleep(0.1)
        def VF(self, ser_id=0, pump_id=1, times=0):
            print(f"[模拟] 抽滤: {times}秒")
            time.sleep(min(times / 10, 0.5))
        def clear(self, ser_id=0):
            print("[模拟] 清空管路")
            time.sleep(0.1)
        def hms(self, ser=0, temp=0, speed=0):
            print(f"[模拟] 加热搅拌: temp={temp}℃, rpm={speed}")
            time.sleep(0.1)
        def detect_temp(self, ser=0, temp=0):
            print(f"[模拟] 温度检测 (目标{temp}℃)")
            time.sleep(0.1)
            return temp
        def step_liquid(self, form_or_to, pull_or_push, volume, ser_id=0):
            print(f"[模拟] 分步移液: {form_or_to} {pull_or_push} {volume}mL")
            time.sleep(0.1)
        def servo_ctrl(self, ser_id=0, servo_id=15, angle=0):
            print(f"[模拟] 舵机控制: servo={servo_id}, angle={angle}")
            time.sleep(0.1)
        def Voltage(self, ser_id=0):
            print("[模拟] 电位测量")
            return 0.0
        def camera_move(self, x=0.0, y=0.0):
            print(f"[模拟] 相机移动: x={x}, y={y}")
            time.sleep(0.1)

    MAS_LEGACY = MockMAS


# ============================================================
# 0. 全局常量与版本信息
# ============================================================
VERSION = "11.0.0-picture-mapped"
BUILD_DATE = "2026-06-15"
MAX_TEMPERATURE_SAFETY = 95.0
MIN_TEMPERATURE_SAFETY = 10.0
DEFAULT_CONFIG_PATH = "config/aspirin_config.json"
SNAPSHOT_DIR = "snapshots"
LOG_DIR = "logs"
REPORT_DIR = "reports"


# ============================================================
# 1. 自定义异常体系
# ============================================================
class MASError(Exception):
    """MAS基础异常"""
    pass

class SynthesisError(MASError):
    """合成过程基础异常"""
    def __init__(self, message: str, cause: Optional[Exception] = None,
                 step: Optional[int] = None, recoverable: bool = False):
        super().__init__(message)
        self.cause = cause
        self.step = step
        self.recoverable = recoverable
        self.timestamp = datetime.now().isoformat()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": self.__class__.__name__,
            "message": str(self),
            "step": self.step,
            "recoverable": self.recoverable,
            "timestamp": self.timestamp,
            "cause": str(self.cause) if self.cause else None,
        }

class RecoverableError(SynthesisError):
    """可恢复异常"""
    def __init__(self, message: str, cause: Optional[Exception] = None,
                 step: Optional[int] = None):
        super().__init__(message, cause, step, recoverable=True)

class CriticalError(SynthesisError):
    """不可恢复严重异常"""
    def __init__(self, message: str, cause: Optional[Exception] = None,
                 step: Optional[int] = None):
        super().__init__(message, cause, step, recoverable=False)

class SafetyError(CriticalError):
    """安全相关异常 - 触发紧急停机"""
    pass

class TopologyError(CriticalError):
    """拓扑扫描异常"""
    pass

class ProtocolError(RecoverableError):
    """协议通信异常"""
    pass

class ContainerOverflowError(SynthesisError):
    """溢流异常"""
    def __init__(self, message: str, current_volume: float = 0.0,
                 max_volume: float = 0.0):
        super().__init__(message, recoverable=True)
        self.current_volume = current_volume
        self.max_volume = max_volume

class ChemicalIncompatibilityError(CriticalError):
    """化学兼容性异常"""
    pass

class SerialError(MASError):
    """串口通讯异常"""
    pass

class VolumeError(MASError):
    """体积异常"""
    pass

class TemperatureError(MASError):
    """温度异常"""
    pass


# ============================================================
# 2. 8口通道枚举（严格匹配图片 0-7）
# ============================================================
class Channel(IntEnum):
    """8联阀通道定义 - 匹配图片编号 0~7"""
    ETHANOL    = 0
    FILTRATE   = 1
    FUNNEL     = 2
    COLD_WATER = 3
    REACTOR    = 4
    HCL        = 5
    WASTE      = 6
    NAHCO3     = 7

    @classmethod
    def get_critical_channels(cls) -> List['Channel']:
        return [ch for ch in cls if ch != cls.WASTE]

    @classmethod
    def get_waste_channels(cls) -> List['Channel']:
        return [cls.WASTE]

    @classmethod
    def from_value(cls, value: int) -> Optional['Channel']:
        try:
            return cls(value)
        except ValueError:
            return None

    @property
    def display_name(self) -> str:
        names = {
            0: "乙醇", 1: "滤液", 2: "砂芯漏斗", 3: "冷水",
            4: "反应瓶", 5: "盐酸", 6: "废液", 7: "饱和碳酸氢钠"
        }
        return names.get(self.value, f"端口{self.value}")


# ============================================================
# 3. 合成状态机（22个状态，完整生命周期）
# ============================================================
class SynthesisState(Enum):
    IDLE              = auto()
    INITIALIZING      = auto()
    SYSTEM_CHECK      = auto()
    HYDRAULIC_PREP    = auto()
    ENV_CALIBRATION   = auto()
    CRUDE_PRODUCT     = auto()
    COLD_WASH_1       = auto()
    COLD_WASH_2       = auto()
    NAHCO3_DISSOLUTION = auto()
    ETHANOL_WASH      = auto()
    HCL_PRECIPITATION = auto()
    FINAL_WASH        = auto()
    PRECIPITATION     = auto()
    SECONDARY_WASH    = auto()
    HARVEST_PREDICT   = auto()
    WASTE_AUDIT       = auto()
    ASSESSMENT        = auto()
    HUMAN_GATE        = auto()
    SHUTDOWN          = auto()
    COMPLETED         = auto()
    ERROR             = auto()
    EMERGENCY_STOP    = auto()
    PAUSED            = auto()

    @classmethod
    def get_step_number(cls, state: 'SynthesisState') -> int:
        step_map = {
            cls.INITIALIZING: 1, cls.SYSTEM_CHECK: 1,
            cls.HYDRAULIC_PREP: 2, cls.ENV_CALIBRATION: 3,
            cls.CRUDE_PRODUCT: 4, cls.COLD_WASH_1: 5,
            cls.COLD_WASH_2: 6, cls.NAHCO3_DISSOLUTION: 7,
            cls.ETHANOL_WASH: 8, cls.HCL_PRECIPITATION: 9,
            cls.FINAL_WASH: 10, cls.PRECIPITATION: 11,
            cls.SECONDARY_WASH: 12, cls.HARVEST_PREDICT: 13,
            cls.WASTE_AUDIT: 14, cls.ASSESSMENT: 15,
            cls.HUMAN_GATE: 16, cls.SHUTDOWN: 17,
        }
        return step_map.get(state, 0)

    @property
    def is_active(self) -> bool:
        return self not in (
            SynthesisState.IDLE, SynthesisState.COMPLETED,
            SynthesisState.ERROR, SynthesisState.EMERGENCY_STOP
        )

    @property
    def is_error_state(self) -> bool:
        return self in (SynthesisState.ERROR, SynthesisState.EMERGENCY_STOP)


# ============================================================
# 4. 端口配置数据类
# ============================================================
@dataclass
class PortProfile:
    """端口物理属性档案"""
    id: int
    name: str
    display_name: str
    is_critical: bool
    description: str
    expected_latency_ms: int = 1500
    material: str = "PP"
    max_pressure_kpa: float = 100.0
    chemical_compatibility: List[str] = field(default_factory=list)
    flow_rate_ml_per_s: float = 5.0
    dead_volume_ml: float = 0.3
    max_volume_ml: float = 100.0
    temperature_range: Tuple[float, float] = (10.0, 80.0)

    def is_chemical_compatible(self, chemical_type: str) -> bool:
        if not self.chemical_compatibility:
            return True
        return chemical_type.lower() in [c.lower() for c in self.chemical_compatibility]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


PORT_MAP: Dict[int, PortProfile] = {
    0: PortProfile(0, "Ethanol", "乙醇", True, "无水乙醇清洗供应",
                   1500, "PP", 100.0, ["ethanol", "organic"], 5.0, 0.3, 250.0, (10.0, 60.0)),
    1: PortProfile(1, "Filtrate", "滤液", True, "滤液收集/中间体转移",
                   1200, "PP", 80.0, ["aqueous", "organic", "acid", "base"], 4.0, 0.2, 150.0, (10.0, 80.0)),
    2: PortProfile(2, "Sintered Funnel", "砂芯漏斗", True, "砂芯漏斗(含置顶搅拌器)",
                   1200, "PP", 80.0, ["aqueous", "organic", "acid", "base"], 3.0, 0.5, 80.0, (10.0, 90.0)),
    3: PortProfile(3, "Cold Water", "冷水", True, "冷去离子水洗涤供应",
                   1000, "PP", 120.0, ["water"], 8.0, 0.2, 500.0, (5.0, 40.0)),
    4: PortProfile(4, "Reactor Flask", "反应瓶", True, "反应瓶（反应产物）",
                   2000, "PC", 150.0, ["acid", "base", "organic"], 2.0, 0.5, 100.0, (10.0, 95.0)),
    5: PortProfile(5, "HCl Acid", "盐酸", True, "盐酸(酸化沉淀)",
                   1500, "PP", 100.0, ["acid", "hcl"], 3.0, 0.3, 250.0, (10.0, 60.0)),
    6: PortProfile(6, "Waste", "废液", False, "废液收集",
                   1000, "PP", 50.0, ["waste", "aqueous", "organic"], 10.0, 0.1, 500.0, (10.0, 60.0)),
    7: PortProfile(7, "NaHCO3 Base", "饱和碳酸氢钠", True, "饱和碳酸氢钠碱洗除杂",
                   1500, "PP", 100.0, ["base", "bicarbonate"], 4.0, 0.3, 250.0, (10.0, 60.0)),
}


# ============================================================
# 5. 实验参数配置
# ============================================================
@dataclass
class SynthesisConfig:
    """阿司匹林合成实验参数"""

    # ---- 串口通讯 ----
    serial_port: str = "COM3"
    baud_rate: int = 9600
    serial_timeout: float = 2.0
    protocol_version: str = "v2.1"
    use_binary_protocol: bool = False

    # ---- 运行模式 ----
    dry_run: bool = False
    dry_run_simulation_speed: float = 10.0
    interactive_mode: bool = False
    auto_confirm: bool = False
    enable_remote_monitor: bool = False
    remote_monitor_port: int = 8765

    # ---- v2 兼容模式 ----
    use_mas_v11_api: bool = False
    test_mode: bool = False

    # ---- 化学计量 ----
    salicylic_acid_mass_g: float = 1.38
    salicylic_acid_mw: float = 138.12
    acetic_anhydride_volume_ml: float = 5.0
    acetic_anhydride_density: float = 1.08
    acetic_anhydride_mw: float = 102.09
    aspirin_mw: float = 180.16
    catalyst_drops: int = 2
    theoretical_yield_g: float = 1.80

    # ---- 反应条件 ----
    reaction_temp: float = 80.0
    reaction_temp_tolerance: float = 1.5
    reaction_temp_max: float = 95.0
    reaction_temp_min: float = 20.0
    reaction_rpm: int = 200
    reaction_time: int = 900

    # ---- 冷却参数 ----
    cooldown_time: int = 60
    cooldown_target_temp: float = 40.0

    # ---- 泵参数 ----
    syringe_volume: float = 20.0
    pump_speed_fast: float = 8.0
    pump_speed_normal: float = 5.0
    pump_speed_slow: float = 2.0
    pump_speed_drip: float = 1.0
    air_purge_volume: float = 5.0
    dead_volume: float = 0.3

    # ---- Step 5: 冷水第一次洗涤 ----
    cold_wash1_water_vol: float = 40.0
    cold_wash1_product_vol: float = 20.0
    cold_wash1_filtrate_vol: float = 36.0
    cold_wash1_wait_time: int = 100

    # ---- Step 6: 冷水第二次洗涤 ----
    cold_wash2_water_vol: float = 10.0
    cold_wash2_drain_vol: float = 60.0

    # ---- Step 7: NaHCO3溶解 ----
    nahco3_vol: float = 24.0
    nahco3_filtrate_vol: float = 20.0
    nahco3_to_reactor_vol: float = 40.0
    nahco3_wait_time: int = 100
    nahco3_pulse_step: float = 5.0

    # ---- Step 8: 乙醇清洗 ----
    ethanol_wash_vol: float = 10.0
    ethanol_wait_time: int = 50
    ethanol_drain_vol: float = 40.0
    ethanol_product_vol: float = 40.0

    # ---- Step 9: 盐酸酸化 ----
    hcl_vol_first: float = 8.0
    hcl_vol_second: float = 2.0
    hcl_filtrate_vols: List[float] = field(default_factory=lambda: [5.0, 10.0, 10.0])
    hcl_wait_time: int = 30
    hcl_drain_vol: float = 40.0

    # ---- Step 10: 冷水终洗 ----
    final_wash_vol: float = 15.0

    # ---- Step 11: 沉淀优化 ----
    precipitation_temp_curve: List[Tuple[float, float, int]] = field(
        default_factory=lambda: [
            (75.0, 65.0, 1800),
            (65.0, 55.0, 2400),
            (55.0, 50.0, 1800),
        ]
    )

    # ---- Step 12: 次级清洗 ----
    secondary_wash_cycles: int = 4
    secondary_wash_volume: float = 15.0
    backwash_pulses: int = 3
    wait_after_recycle: int = 100

    # ---- 真空过滤 ----
    vacuum_filter_time: int = 10
    vacuum_filter_extended: int = 20
    settling_time: int = 30

    # ---- 视觉检测 ----
    camera_index: int = 0
    enable_camera: bool = True
    dissolution_threshold: float = 25.0
    bubble_threshold: float = 0.01

    # ---- 容量与安全 ----
    max_retry: int = 3
    command_delay: float = 0.5
    overflow_check_interval: int = 10
    max_funnel_volume: float = 80.0
    self_check_enabled: bool = True
    self_check_purge_vol: float = 2.0

    # ---- 机器学习 ----
    ml_sampling_interval: float = 5.0
    ml_feature_buffer_size: int = 1000
    enable_anomaly_detection: bool = True
    enable_yield_prediction: bool = True
    enable_visualization: bool = True
    anomaly_contamination: float = 0.05
    yield_model_alpha: float = 1.0

    # ---- PID 温度控制 ----
    pid_kp: float = 2.0
    pid_ki: float = 0.1
    pid_kd: float = 0.5
    pid_integral_limit: float = 50.0
    pid_output_min: float = 0.0
    pid_output_max: float = 100.0

    # ---- 阿伦尼乌斯动力学 ----
    arrhenius_pre_exp: float = 1.2e9
    arrhenius_ea: float = 88.0
    arrhenius_r: float = 8.314

    # ---- 产率记录 ----
    historical_yields: List[Dict[str, float]] = field(default_factory=list)

    # ============================================================
    # v2.0 兼容属性映射（简洁命名）
    # ============================================================
    @property
    def REACTION_TEMP(self): return self.reaction_temp
    @property
    def REACTION_RPM(self): return self.reaction_rpm
    @property
    def REACTION_TIME(self): return self.reaction_time
    @property
    def COLD_WASH1_WATER(self): return self.cold_wash1_water_vol
    @property
    def COLD_WASH1_PRODUCT(self): return self.cold_wash1_product_vol
    @property
    def COLD_WASH1_FILTRATE(self): return self.cold_wash1_filtrate_vol
    @property
    def COLD_WASH1_WAIT(self): return self.cold_wash1_wait_time
    @property
    def COLD_WASH2_WATER(self): return self.cold_wash2_water_vol
    @property
    def COLD_WASH2_DRAIN(self): return self.cold_wash2_drain_vol
    @property
    def NAHCO3_VOLUME(self): return self.nahco3_vol
    @property
    def NAHCO3_FILTRATE(self): return self.nahco3_filtrate_vol
    @property
    def NAHCO3_WAIT(self): return self.nahco3_wait_time
    @property
    def NAHCO3_TO_REACTOR(self): return self.nahco3_to_reactor_vol
    @property
    def ETHANOL_VOLUME(self): return self.ethanol_wash_vol
    @property
    def ETHANOL_WAIT(self): return self.ethanol_wait_time
    @property
    def ETHANOL_DRAIN(self): return self.ethanol_drain_vol
    @property
    def ETHANOL_PRODUCT(self): return self.ethanol_product_vol
    @property
    def HCL_FIRST(self): return self.hcl_vol_first
    @property
    def HCL_SECOND(self): return self.hcl_vol_second
    @property
    def HCL_FILTRATE1(self): return self.hcl_filtrate_vols[0]
    @property
    def HCL_FILTRATE2(self): return self.hcl_filtrate_vols[1]
    @property
    def HCL_FILTRATE3(self): return self.hcl_filtrate_vols[2]
    @property
    def HCL_WAIT(self): return self.hcl_wait_time
    @property
    def HCL_DRAIN(self): return self.hcl_drain_vol
    @property
    def VACUUM_TIME(self): return self.vacuum_filter_time
    @property
    def PORT_ETHANOL(self): return Channel.ETHANOL.value
    @property
    def PORT_FILTRATE(self): return Channel.FILTRATE.value
    @property
    def PORT_FUNNEL(self): return Channel.FUNNEL.value
    @property
    def PORT_COLD_WATER(self): return Channel.COLD_WATER.value
    @property
    def PORT_REACTOR(self): return Channel.REACTOR.value
    @property
    def PORT_HCL(self): return Channel.HCL.value
    @property
    def PORT_WASTE(self): return Channel.WASTE.value
    @property
    def PORT_NAHCO3(self): return Channel.NAHCO3.value

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if 'precipitation_temp_curve' in data:
            data['precipitation_temp_curve'] = [
                list(item) if isinstance(item, tuple) else item
                for item in data['precipitation_temp_curve']
            ]
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SynthesisConfig":
        filtered = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        if 'precipitation_temp_curve' in filtered:
            filtered['precipitation_temp_curve'] = [
                tuple(item) if isinstance(item, list) else item
                for item in filtered['precipitation_temp_curve']
            ]
        return cls(**filtered)

    @classmethod
    def from_file(cls, path: str) -> "SynthesisConfig":
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls.from_dict(data)

    def save_to_file(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2, ensure_ascii=False)

    def validate(self) -> List[str]:
        warnings = []
        if self.reaction_temp > self.reaction_temp_max:
            warnings.append(f"反应温度 {self.reaction_temp}℃ 超过安全上限 {self.reaction_temp_max}℃")
        if self.reaction_temp < self.reaction_temp_min:
            warnings.append(f"反应温度 {self.reaction_temp}℃ 低于安全下限 {self.reaction_temp_min}℃")
        if self.syringe_volume <= 0:
            warnings.append("注射器容积必须大于0")
        if self.pump_speed_fast <= 0 or self.pump_speed_normal <= 0:
            warnings.append("泵速必须大于0")
        if self.cold_wash1_water_vol > self.max_funnel_volume:
            warnings.append(f"冷水洗涤体积 {self.cold_wash1_water_vol}mL 超过漏斗容量 {self.max_funnel_volume}mL")
        molar_ratio = self.calculate_molar_ratio()
        if molar_ratio < 1.0:
            warnings.append(f"乙酸酐/水杨酸摩尔比 {molar_ratio:.2f} < 1.0")
        if molar_ratio > 3.0:
            warnings.append(f"乙酸酐/水杨酸摩尔比 {molar_ratio:.2f} > 3.0")
        if self.dry_run and self.dry_run_simulation_speed < 0.1:
            warnings.append(f"Dry-run速度 {self.dry_run_simulation_speed}x 过小")
        if self.dry_run and self.dry_run_simulation_speed > 1000:
            warnings.append(f"Dry-run速度 {self.dry_run_simulation_speed}x 过大")
        if self.reaction_temp_max > MAX_TEMPERATURE_SAFETY:
            warnings.append(f"反应温度上限 {self.reaction_temp_max}℃ 超过绝对安全上限 {MAX_TEMPERATURE_SAFETY}℃")
        return warnings

    def calculate_yield(self, actual_mass_g: float) -> float:
        if self.theoretical_yield_g <= 0:
            return 0.0
        return (actual_mass_g / self.theoretical_yield_g) * 100.0

    def calculate_molar_ratio(self) -> float:
        salicylic_mol = self.salicylic_acid_mass_g / self.salicylic_acid_mw
        acetic_mass = self.acetic_anhydride_volume_ml * self.acetic_anhydride_density
        acetic_mol = acetic_mass / self.acetic_anhydride_mw
        return acetic_mol / salicylic_mol if salicylic_mol > 0 else 0.0

    def calculate_theoretical_yield(self) -> float:
        salicylic_mol = self.salicylic_acid_mass_g / self.salicylic_acid_mw
        return salicylic_mol * self.aspirin_mw

    def arrhenius_rate_constant(self, temp_c: float) -> float:
        temp_k = temp_c + 273.15
        return self.arrhenius_pre_exp * math.exp(
            -self.arrhenius_ea * 1000 / (self.arrhenius_r * temp_k)
        )

    def predict_conversion(self, temp_c: float, time_s: float) -> float:
        k = self.arrhenius_rate_constant(temp_c)
        conversion = 1.0 - math.exp(-k * time_s)
        return min(conversion, 1.0)

    def predict_half_life(self, temp_c: float) -> float:
        k = self.arrhenius_rate_constant(temp_c)
        return math.log(2) / k if k > 0 else float('inf')

    def get_checksum(self) -> str:
        data = json.dumps(self.to_dict(), sort_keys=True)
        return hashlib.sha256(data.encode()).hexdigest()[:16]


# ============================================================
# 6. 高级监控与诊断子系统
# ============================================================
class LogLevel(Enum):
    INFO     = "INFO"
    WARNING  = "WARN"
    CRITICAL = "CRIT"
    DEBUG    = "DEBUG"
    ML       = "ML"
    DRYRUN   = "DRY"
    SAFETY   = "SAFE"
    PROTOCOL = "PROTO"
    METRIC   = "METRIC"


class MLLogger:
    """多维度日志系统（9种级别 + 结构化JSONL）"""

    def __init__(self, name: str = "MAS_8Port_v11"):
        self.name = name
        self.ml_buffer: deque = deque(maxlen=10000)
        self.metric_buffer: deque = deque(maxlen=5000)
        self.dry_run_mode = False
        self._lock = threading.Lock()
        self._structured_logs: List[Dict] = []
        self._session_id = uuid.uuid4().hex[:8]
        self._setup_logging()

    def _setup_logging(self):
        log_dir = Path(LOG_DIR)
        log_dir.mkdir(exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.logger = logging.getLogger(f"{self.name}_{self._session_id}")
        self.logger.setLevel(logging.DEBUG)
        self.logger.handlers.clear()
        fh = logging.FileHandler(
            log_dir / f"{self.name}_{timestamp}.log", encoding="utf-8"
        )
        fh.setLevel(logging.DEBUG)
        formatter = logging.Formatter(
            "[%(asctime)s] %(levelname)-7s | %(name)s | %(message)s",
            datefmt="%H:%M:%S"
        )
        fh.setFormatter(formatter)
        self.logger.addHandler(fh)
        self._json_handler = logging.FileHandler(
            log_dir / f"{self.name}_{timestamp}_structured.jsonl", encoding="utf-8"
        )
        self._json_handler.setLevel(logging.DEBUG)
        self.logger.addHandler(self._json_handler)
        ch = logging.StreamHandler(sys.stdout)
        ch.setLevel(logging.INFO)
        ch.setFormatter(formatter)
        self.logger.addHandler(ch)

    def log(self, msg: str, level: str = "INFO", extra: Optional[Dict] = None):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        prefix = "[DRY-RUN] " if self.dry_run_mode and level not in ("DRY", "ML") else ""
        full_msg = f"{prefix}{msg}"
        structured = {
            "timestamp": ts, "session_id": self._session_id,
            "level": level, "message": msg,
            "dry_run": self.dry_run_mode, "extra": extra or {}
        }
        with self._lock:
            self._structured_logs.append(structured)
        if level == "CRIT":
            self.logger.critical(full_msg)
        elif level == "WARN":
            self.logger.warning(full_msg)
        elif level == "DEBUG":
            self.logger.debug(full_msg)
        elif level == "ML":
            self.ml_buffer.append({"timestamp": ts, "data": msg, "extra": extra})
            self.logger.info(f"[ML] {full_msg}")
        elif level == "DRY":
            self.logger.info(f"[DRY-RUN] {msg}")
        elif level == "SAFE":
            self.logger.critical(f"[SAFETY] {full_msg}")
        elif level == "PROTO":
            self.logger.debug(f"[PROTO] {full_msg}")
        elif level == "METRIC":
            self.metric_buffer.append({"timestamp": ts, "metric": msg, "extra": extra})
            self.logger.info(f"[METRIC] {full_msg}")
        else:
            self.logger.info(full_msg)

    def get_ml_data(self) -> List[Dict]:
        return list(self.ml_buffer)

    def get_metrics(self) -> List[Dict]:
        return list(self.metric_buffer)

    def save_structured_logs(self, path: str):
        with open(path, "w", encoding="utf-8") as f:
            for entry in self._structured_logs:
                f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")

    def get_log_stats(self) -> Dict[str, int]:
        level_counts = Counter(entry.get("level", "UNKNOWN") for entry in self._structured_logs)
        return dict(level_counts)


logger = MLLogger()


# ============================================================
# 7. PID 控制器（条件积分抗饱和）
# ============================================================
class PIDController:
    """自适应 PID 温度控制器"""

    def __init__(self, kp: float = 2.0, ki: float = 0.1, kd: float = 0.5,
                 integral_limit: float = 50.0,
                 output_min: float = 0.0, output_max: float = 100.0,
                 derivative_filter_coeff: float = 0.1):
        self.kp = kp
        self.ki = ki
        self.kd = kd
        self.integral_limit = integral_limit
        self.output_min = output_min
        self.output_max = output_max
        self.derivative_filter_coeff = derivative_filter_coeff
        self._integral = 0.0
        self._last_error = 0.0
        self._last_derivative = 0.0
        self._first_run = True

    def compute(self, setpoint: float, measurement: float, dt: float) -> float:
        if dt <= 0:
            return 0.0
        error = setpoint - measurement
        p_term = self.kp * error
        raw_output = p_term + self.ki * self._integral
        if not self._first_run:
            raw_output += self.kd * ((error - self._last_error) / dt)
        output_unsaturated = (self.output_min < raw_output < self.output_max)
        if output_unsaturated or abs(error) < 2.0:
            self._integral += error * dt
        self._integral = max(-self.integral_limit, min(self.integral_limit, self._integral))
        i_term = self.ki * self._integral
        if self._first_run:
            derivative = 0.0
            self._first_run = False
        else:
            raw_derivative = (error - self._last_error) / dt
            alpha = self.derivative_filter_coeff
            derivative = alpha * raw_derivative + (1 - alpha) * self._last_derivative
        d_term = self.kd * derivative
        self._last_error = error
        self._last_derivative = derivative
        output = p_term + i_term + d_term
        output = max(self.output_min, min(self.output_max, output))
        return output

    def reset(self):
        self._integral = 0.0
        self._last_error = 0.0
        self._last_derivative = 0.0
        self._first_run = True

    def get_state(self) -> Dict[str, float]:
        return {
            "integral": self._integral,
            "last_error": self._last_error,
            "last_derivative": self._last_derivative,
        }


# ============================================================
# 8. 机器学习引擎
# ============================================================
class MLEngine:
    """机器学习引擎 - 异常检测与产率预测"""

    def __init__(self, config: SynthesisConfig):
        self.config = config
        self.feature_names = [
            "temperature", "target_temp", "pressure", "elapsed_time",
            "conversion", "rate_constant", "pump_position", "valve_position",
            "viscosity_estimate", "ph_estimate"
        ]
        self._feature_buffer: deque = deque(maxlen=config.ml_feature_buffer_size)
        self._training_data: List[Dict] = []
        self.anomaly_detector = None
        self.yield_predictor = None
        self.scaler = None

        if SKLEARN_AVAILABLE and config.enable_anomaly_detection:
            try:
                self.anomaly_detector = IsolationForest(
                    contamination=config.anomaly_contamination, random_state=42, n_estimators=100
                )
                logger.log("Anomaly detector (IsolationForest) initialized", "ML")
            except Exception as e:
                logger.log(f"Anomaly detector init failed: {e}", "WARN")

        if SKLEARN_AVAILABLE and config.enable_yield_prediction:
            try:
                self.scaler = StandardScaler()
                self.yield_predictor = Ridge(alpha=config.yield_model_alpha)
                self._yield_model_fitted = False
                logger.log("Yield predictor (Ridge) initialized", "ML")
            except Exception as e:
                logger.log(f"Yield predictor init failed: {e}", "WARN")

        if config.historical_yields:
            self._load_historical_data(config.historical_yields)

    def _load_historical_data(self, data: List[Dict[str, float]]):
        if not data or not SKLEARN_AVAILABLE:
            return
        try:
            X, y = [], []
            for record in data:
                features = [
                    record.get("reaction_temp", 80.0),
                    record.get("reaction_time", 900.0) / 60.0,
                    record.get("molar_ratio", 1.5),
                    record.get("wash_cycles", 4.0),
                    record.get("nahco3_vol", 24.0),
                    record.get("hcl_vol", 10.0),
                ]
                X.append(features)
                y.append(record.get("yield_percent", 50.0))
            if len(X) >= 3 and self.yield_predictor and self.scaler:
                X_scaled = self.scaler.fit_transform(np.array(X))
                self.yield_predictor.fit(X_scaled, y)
                self._yield_model_fitted = True
                logger.log(f"Yield model trained on {len(X)} historical records", "ML")
        except Exception as e:
            logger.log(f"Historical data loading failed: {e}", "WARN")

    def extract_features(self, sensor_data: Dict[str, float],
                         config: SynthesisConfig, elapsed_time: float) -> Dict[str, float]:
        temp = sensor_data.get("temperature", 25.0)
        target = sensor_data.get("target_temp", 80.0)
        pressure = sensor_data.get("pressure", 101.3)
        features = {
            "temperature": temp, "target_temp": target,
            "temp_error": target - temp, "pressure": pressure,
            "elapsed_time": elapsed_time,
        }
        rate_k = config.arrhenius_rate_constant(temp)
        conversion = config.predict_conversion(temp, elapsed_time)
        features["rate_constant"] = rate_k
        features["conversion"] = conversion
        features["log_rate_constant"] = math.log(max(rate_k, 1e-30))
        if len(self._feature_buffer) > 0:
            recent_temps = [f.get("temperature", temp) for f in list(self._feature_buffer)[-10:]]
            if len(recent_temps) > 1:
                features["temp_trend"] = (recent_temps[-1] - recent_temps[0]) / len(recent_temps)
                features["temp_std"] = statistics.stdev(recent_temps)
            else:
                features["temp_trend"] = 0.0
                features["temp_std"] = 0.0
        else:
            features["temp_trend"] = 0.0
            features["temp_std"] = 0.0
        self._feature_buffer.append(features)
        return features

    def detect_anomaly(self, features: Dict[str, float]) -> Tuple[bool, float]:
        if not self.anomaly_detector or not SKLEARN_AVAILABLE:
            return False, 0.0
        try:
            feature_vector = [features.get(name, 0.0) for name in self.feature_names]
            while len(feature_vector) < len(self.feature_names):
                feature_vector.append(0.0)
            if not hasattr(self.anomaly_detector, 'estimator_'):
                if len(self._feature_buffer) >= 20:
                    training_data = []
                    for f in self._feature_buffer:
                        row = [f.get(name, 0.0) for name in self.feature_names]
                        training_data.append(row)
                    self.anomaly_detector.fit(training_data)
                    logger.log("Anomaly detector trained on buffer data", "ML")
                else:
                    return False, 0.0
            X = np.array([feature_vector])
            prediction = self.anomaly_detector.predict(X)[0]
            score = self.anomaly_detector.decision_function(X)[0]
            is_anomaly = prediction == -1
            if is_anomaly:
                logger.log(f"ANOMALY DETECTED! Score: {score:.4f}, Features: {features}", "SAFE")
            return is_anomaly, float(score)
        except Exception as e:
            logger.log(f"Anomaly detection error: {e}", "WARN")
            return False, 0.0

    def predict_yield(self, experiment_features: Dict[str, float]) -> Optional[float]:
        if not self.yield_predictor or not SKLEARN_AVAILABLE or not self._yield_model_fitted:
            return None
        try:
            feature_vector = [
                experiment_features.get("reaction_temp", 80.0),
                experiment_features.get("reaction_time", 900.0) / 60.0,
                experiment_features.get("molar_ratio", 1.5),
                experiment_features.get("wash_cycles", 4.0),
                experiment_features.get("nahco3_vol", 24.0),
                experiment_features.get("hcl_vol", 10.0),
            ]
            X = self.scaler.transform(np.array([feature_vector]))
            prediction = self.yield_predictor.predict(X)[0]
            return max(0.0, min(100.0, prediction))
        except Exception as e:
            logger.log(f"Yield prediction error: {e}", "WARN")
            return None

    def update_yield_model(self, experiment_features: Dict[str, float], actual_yield: float):
        if not self.yield_predictor or not SKLEARN_AVAILABLE:
            return
        self._training_data.append({"features": experiment_features, "yield": actual_yield})
        if len(self._training_data) % 5 == 0 and len(self._training_data) >= 5:
            try:
                X, y = [], []
                for record in self._training_data:
                    feat = record["features"]
                    X.append([
                        feat.get("reaction_temp", 80.0),
                        feat.get("reaction_time", 900.0) / 60.0,
                        feat.get("molar_ratio", 1.5),
                        feat.get("wash_cycles", 4.0),
                        feat.get("nahco3_vol", 24.0),
                        feat.get("hcl_vol", 10.0),
                    ])
                    y.append(record["yield"])
                X_arr = np.array(X)
                X_scaled = self.scaler.fit_transform(X_arr)
                self.yield_predictor.fit(X_scaled, y)
                self._yield_model_fitted = True
                logger.log(f"Yield model retrained on {len(X)} samples", "ML")
            except Exception as e:
                logger.log(f"Yield model update failed: {e}", "WARN")

    def get_feature_statistics(self) -> Dict[str, Dict[str, float]]:
        if not self._feature_buffer:
            return {}
        stats = {}
        for name in self.feature_names:
            values = [f.get(name, 0.0) for f in self._feature_buffer if name in f]
            if values:
                stats[name] = {
                    "mean": statistics.mean(values),
                    "std": statistics.stdev(values) if len(values) > 1 else 0.0,
                    "min": min(values), "max": max(values), "count": len(values)
                }
        return stats


# ============================================================
# 9. 实验数据记录器
# ============================================================
class ExperimentLogger:
    """实验数据记录器（JSON快照 + HTML报告 + 图表）"""

    def __init__(self, config: SynthesisConfig):
        self.config = config
        self.start_time = datetime.now()
        self.records: List[Dict] = []
        self.sensor_history: deque = deque(maxlen=config.ml_feature_buffer_size)
        self.temperature_history: deque = deque(maxlen=1000)
        self.pressure_history: deque = deque(maxlen=500)
        self.ml_feature_history: deque = deque(maxlen=2000)
        self.transfer_log: List[Dict] = []
        self.error_log: List[Dict] = []
        self.metadata = {
            "experiment": "Aspirin_Synthesis_8Port_v11",
            "version": VERSION,
            "build_date": BUILD_DATE,
            "start_time": self.start_time.isoformat(),
            "config": config.to_dict(),
            "config_checksum": config.get_checksum(),
            "molar_ratio": config.calculate_molar_ratio(),
            "theoretical_yield_g": config.calculate_theoretical_yield(),
        }
        ts = self.start_time.strftime('%Y%m%d_%H%M%S')
        self._output_path = Path(LOG_DIR) / f"experiment_{ts}.json"
        self._report_path = Path(REPORT_DIR) / f"report_{ts}.html"
        self._snapshot_path = Path(SNAPSHOT_DIR) / f"snapshot_{ts}.json"
        self._plot_path = Path(LOG_DIR) / f"plots_{ts}.png"
        for d in [LOG_DIR, SNAPSHOT_DIR, REPORT_DIR]:
            Path(d).mkdir(exist_ok=True)
        self._step_start_times: Dict[str, float] = {}
        self._step_durations: Dict[str, float] = {}
        self._step_count = 0

    def record_event(self, event_type: str, details: Dict[str, Any]):
        entry = {
            "timestamp": datetime.now().isoformat(),
            "elapsed_s": (datetime.now() - self.start_time).total_seconds(),
            "type": event_type, **details,
        }
        self.records.append(entry)

    def record_step_start(self, step_name: str, step_num: int):
        self._step_start_times[step_name] = time.time()
        self._step_count += 1
        self.record_event("step_start", {"step": step_name, "step_num": step_num})
        print(f"\n{'='*60}")
        print(f"步骤 {self._step_count}: {step_name}")
        print(f"{'='*60}")
        logger.log(f"{'='*60}", "DEBUG")
        logger.log(f"  Step {step_num}: {step_name} STARTED", "INFO")
        logger.log(f"{'='*60}", "DEBUG")

    def record_step_end(self, step_name: str, step_num: int, success: bool = True):
        start = self._step_start_times.get(step_name, time.time())
        duration = time.time() - start
        self._step_durations[step_name] = duration
        self.record_event("step_end", {
            "step": step_name, "step_num": step_num,
            "success": success, "duration_s": round(duration, 2)
        })
        status = "✓ COMPLETED" if success else "✗ FAILED"
        print(f"✓ {step_name}完成" if success else f"✗ {step_name}失败")
        logger.log(
            f"  Step {step_num}: {step_name} {status} ({duration:.1f}s)",
            "INFO" if success else "CRIT"
        )

    def record_transfer(self, source: str, dest: str, volume: float,
                        channel_src: int, channel_dst: int, detail: str = ""):
        entry = {
            "source": source, "dest": dest, "volume_mL": volume,
            "channel_src": channel_src, "channel_dst": channel_dst,
            "detail": detail, "timestamp": datetime.now().isoformat()
        }
        self.transfer_log.append(entry)
        self.record_event("transfer", entry)

    def record_temperature(self, temp: float, target: Optional[float] = None,
                           pid_output: Optional[float] = None):
        entry = {"time": time.time(), "temp": temp, "target": target, "pid_output": pid_output}
        self.temperature_history.append(entry)
        self.record_event("temperature", {
            "value_C": round(temp, 2), "target_C": target,
            "pid_output_pct": round(pid_output, 2) if pid_output else None
        })

    def record_pressure(self, pressure: float):
        self.pressure_history.append({"time": time.time(), "pressure": pressure})
        self.record_event("pressure", {"value_kPa": round(pressure, 2)})

    def record_sensor_snapshot(self, sensors: Dict[str, Any]):
        snapshot = {"timestamp": time.time(), "sensors": sensors}
        self.sensor_history.append(snapshot)
        self.record_event("sensor_snapshot", sensors)

    def record_ml_feature(self, feature_name: str, value: float, context: Optional[Dict] = None):
        self.ml_feature_history.append({
            "timestamp": time.time(), "feature": feature_name,
            "value": value, "context": context or {}
        })
        self.record_event("ml_feature", {
            "feature": feature_name, "value": value, "context": context or {}
        })
        logger.log(f"ML Feature [{feature_name}]: {value:.4f}", "ML",
                   extra={"feature": feature_name, "value": value})

    def record_error(self, error: SynthesisError):
        entry = error.to_dict()
        self.error_log.append(entry)
        self.record_event("error", entry)

    def record_yield(self, actual_mass_g: float, yield_pct: float,
                     predicted_yield: Optional[float] = None):
        self.record_event("yield", {
            "actual_mass_g": actual_mass_g,
            "theoretical_mass_g": self.config.theoretical_yield_g,
            "yield_percent": round(yield_pct, 2),
            "predicted_yield_percent": round(predicted_yield, 2) if predicted_yield else None,
            "prediction_error_pct": round(abs(yield_pct - predicted_yield), 2) if predicted_yield else None,
        })

    def record_audit(self, action: str, actor: str = "system", details: Optional[Dict] = None):
        self.record_event("audit", {
            "action": action, "actor": actor,
            "details": details or {},
            "config_checksum": self.config.get_checksum(),
        })

    def save_snapshot(self, state_obj: Dict[str, Any]):
        try:
            snapshot_data = {
                "state": state_obj,
                "timestamp": datetime.now().isoformat(),
                "records_count": len(self.records),
                "checksum": hashlib.sha256(
                    json.dumps(state_obj, sort_keys=True, default=str).encode()
                ).hexdigest()[:16],
            }
            with open(self._snapshot_path, "w", encoding="utf-8") as f:
                json.dump(snapshot_data, f, indent=2, ensure_ascii=False, default=str)
            logger.log(f"State snapshot saved: {self._snapshot_path}", "DEBUG")
        except Exception as e:
            logger.log(f"Snapshot save failed: {e}", "WARN")

    def load_snapshot(self) -> Optional[Dict[str, Any]]:
        try:
            snap_dir = Path(SNAPSHOT_DIR)
            snapshots = sorted(snap_dir.glob("snapshot_*.json"), key=lambda p: p.stat().st_mtime)
            if snapshots:
                latest = snapshots[-1]
                with open(latest, "r", encoding="utf-8") as f:
                    data = json.load(f)
                stored_checksum = data.get("checksum", "")
                state = data.get("state", {})
                computed = hashlib.sha256(
                    json.dumps(state, sort_keys=True, default=str).encode()
                ).hexdigest()[:16]
                if stored_checksum == computed:
                    logger.log(f"Loaded snapshot from {latest}", "INFO")
                    return state
                else:
                    logger.log(f"Snapshot checksum mismatch!", "SAFE")
        except Exception as e:
            logger.log(f"Snapshot load failed: {e}", "WARN")
        return None

    def generate_plots(self) -> Optional[str]:
        if not MATPLOTLIB_AVAILABLE or not self.temperature_history:
            return None
        try:
            fig = plt.figure(figsize=(16, 12))
            gs = GridSpec(3, 2, figure=fig, hspace=0.3, wspace=0.3)
            ax1 = fig.add_subplot(gs[0, :])
            temps = list(self.temperature_history)
            times = [(t["time"] - temps[0]["time"]) / 60.0 for t in temps]
            temp_vals = [t["temp"] for t in temps]
            targets = [t.get("target") for t in temps]
            ax1.plot(times, temp_vals, 'b-', linewidth=1.5, label='Actual Temp')
            valid_targets = [(t, v) for t, v in zip(times, targets) if v is not None]
            if valid_targets:
                ax1.plot([t for t, _ in valid_targets], [v for _, v in valid_targets],
                         'r--', linewidth=1.0, alpha=0.7, label='Target Temp')
            ax1.set_xlabel('Time (min)')
            ax1.set_ylabel('Temperature (℃)')
            ax1.set_title('Temperature Profile')
            ax1.legend()
            ax1.grid(True, alpha=0.3)

            ax2 = fig.add_subplot(gs[1, 0])
            conversions = [f for f in self.ml_feature_history if "conversion" in f.get("feature", "")]
            if conversions:
                conv_times = [(f["timestamp"] - self.start_time.timestamp()) / 60.0 for f in conversions]
                conv_vals = [f["value"] * 100 for f in conversions]
                ax2.plot(conv_times, conv_vals, 'g-', linewidth=1.5)
                ax2.set_xlabel('Time (min)')
                ax2.set_ylabel('Conversion (%)')
                ax2.set_title('Reaction Conversion (Arrhenius Model)')
                ax2.grid(True, alpha=0.3)
                ax2.set_ylim(0, 105)

            ax3 = fig.add_subplot(gs[1, 1])
            anomalies = [f for f in self.ml_feature_history if "anomaly" in f.get("feature", "")]
            if anomalies:
                anom_times = [(f["timestamp"] - self.start_time.timestamp()) / 60.0 for f in anomalies]
                anom_vals = [f["value"] for f in anomalies]
                ax3.plot(anom_times, anom_vals, 'm-', linewidth=1.0)
                ax3.axhline(y=0, color='r', linestyle='--', alpha=0.5, label='Threshold')
                ax3.set_xlabel('Time (min)')
                ax3.set_ylabel('Anomaly Score')
                ax3.set_title('Anomaly Detection')
                ax3.legend()
                ax3.grid(True, alpha=0.3)

            ax4 = fig.add_subplot(gs[2, 0])
            if self._step_durations:
                steps = list(self._step_durations.keys())
                durations = list(self._step_durations.values())
                ax4.barh(range(len(steps)), durations, color='steelblue', alpha=0.8)
                ax4.set_yticks(range(len(steps)))
                ax4.set_yticklabels(steps, fontsize=8)
                ax4.set_xlabel('Duration (s)')
                ax4.set_title('Step Duration')
                ax4.grid(True, alpha=0.3, axis='x')

            ax5 = fig.add_subplot(gs[2, 1])
            if self.transfer_log:
                volume_by_type = defaultdict(float)
                for t in self.transfer_log:
                    volume_by_type[t.get("detail", "other")] += t.get("volume_mL", 0)
                if volume_by_type:
                    labels = list(volume_by_type.keys())
                    sizes = list(volume_by_type.values())
                    ax5.pie(sizes, labels=labels, autopct='%1.1f%%', startangle=90)
                    ax5.set_title('Volume Distribution by Transfer Type')

            plt.suptitle(f'Aspirin Synthesis Report - {self.start_time.strftime("%Y-%m-%d %H:%M")}',
                         fontsize=14, fontweight='bold')
            fig.savefig(self._plot_path, dpi=150, bbox_inches='tight')
            plt.close(fig)
            logger.log(f"Plots saved: {self._plot_path}", "INFO")
            return str(self._plot_path)
        except Exception as e:
            logger.log(f"Plot generation failed: {e}", "WARN")
            return None

    def generate_html_report(self) -> str:
        end_time = datetime.now()
        duration = (end_time - self.start_time).total_seconds()
        total_transfers = len(self.transfer_log)
        total_volume = sum(t.get("volume_mL", 0) for t in self.transfer_log)
        step_summary = "\n".join([
            f"<tr><td>{html.escape(name)}</td><td>{dur:.1f}s</td></tr>"
            for name, dur in self._step_durations.items()
        ])
        error_summary = "\n".join([
            f"<tr><td>{html.escape(e.get('type',''))}</td><td>{html.escape(e.get('message',''))}</td>"
            f"<td>{html.escape(e.get('timestamp',''))}</td></tr>"
            for e in self.error_log
        ])
        html_content = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Aspirin Synthesis Report</title>
<style>
body {{ font-family: Arial, sans-serif; margin: 20px; background: #f5f5f5; }}
.container {{ max-width: 1200px; margin: auto; background: white; padding: 30px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }}
h1 {{ color: #2c3e50; border-bottom: 2px solid #3498db; padding-bottom: 10px; }}
h2 {{ color: #34495e; margin-top: 30px; }}
table {{ border-collapse: collapse; width: 100%; margin: 15px 0; }}
th, td {{ border: 1px solid #ddd; padding: 8px 12px; text-align: left; }}
th {{ background: #3498db; color: white; }}
tr:nth-child(even) {{ background: #f2f2f2; }}
.metric {{ display: inline-block; background: #ecf0f1; padding: 10px 20px; margin: 5px; border-radius: 5px; font-size: 18px; }}
.metric strong {{ color: #2c3e50; }}
</style></head><body>
<div class="container">
<h1>🧪 MLabs MAS 阿司匹林合成实验报告 v11.0</h1>
<p>生成时间: {end_time.strftime("%Y-%m-%d %H:%M:%S")}</p>
<h2>📊 实验概要</h2>
<div class="metric"><strong>总时长</strong><br>{duration/60:.1f} min</div>
<div class="metric"><strong>事件数</strong><br>{len(self.records)}</div>
<div class="metric"><strong>转移数</strong><br>{total_transfers}</div>
<div class="metric"><strong>总转移体积</strong><br>{total_volume:.1f} mL</div>
<div class="metric"><strong>错误数</strong><br>{len(self.error_log)}</div>
<h2>⚙️ 实验配置</h2>
<table>
<tr><th>参数</th><th>值</th></tr>
<tr><td>水杨酸投料量</td><td>{self.config.salicylic_acid_mass_g} g</td></tr>
<tr><td>乙酸酐体积</td><td>{self.config.acetic_anhydride_volume_ml} mL</td></tr>
<tr><td>反应温度</td><td>{self.config.reaction_temp} ℃</td></tr>
<tr><td>反应时间</td><td>{self.config.reaction_time/60:.0f} min</td></tr>
<tr><td>搅拌转速</td><td>{self.config.reaction_rpm} rpm</td></tr>
<tr><td>摩尔比(Ac₂O/SA)</td><td>{self.config.calculate_molar_ratio():.2f}</td></tr>
<tr><td>理论产率</td><td>{self.config.theoretical_yield_g:.2f} g</td></tr>
<tr><td>配置校验和</td><td>{self.config.get_checksum()}</td></tr>
<tr><td>API模式</td><td>{"MAS_v11原始API (经典模式)" if self.config.use_mas_v11_api else "v11高级协议 (高级模式)"}</td></tr>
<tr><td>Dry-Run</td><td>{"是" if self.config.dry_run else "否"}</td></tr>
</table>
<h2>⏱️ 步骤耗时</h2>
<table><tr><th>步骤</th><th>耗时</th></tr>{step_summary}</table>
<h2>❌ 错误记录</h2>
<table><tr><th>类型</th><th>消息</th><th>时间</th></tr>
{error_summary if error_summary else '<tr><td colspan="3">无错误</td></tr>'}</table>
</div></body></html>"""
        with open(self._report_path, "w", encoding="utf-8") as f:
            f.write(html_content)
        logger.log(f"HTML report saved: {self._report_path}", "INFO")
        return str(self._report_path)

    def save(self):
        output = {
            **self.metadata,
            "end_time": datetime.now().isoformat(),
            "duration_s": (datetime.now() - self.start_time).total_seconds(),
            "total_events": len(self.records),
            "total_transfers": len(self.transfer_log),
            "total_errors": len(self.error_log),
            "sensor_samples": len(self.sensor_history),
            "temp_samples": len(self.temperature_history),
            "ml_feature_samples": len(self.ml_feature_history),
            "step_durations": self._step_durations,
            "records": self.records,
            "transfer_log": self.transfer_log,
            "error_log": self.error_log,
        }
        with open(self._output_path, "w", encoding="utf-8") as f:
            json.dump(output, f, indent=2, ensure_ascii=False, default=str)
        logger.log(f"Experiment log saved: {self._output_path}", "INFO")
        ts = self.start_time.strftime('%Y%m%d_%H%M%S')
        logger.save_structured_logs(str(Path(LOG_DIR) / f"structured_{ts}.jsonl"))
        self.generate_plots()
        self.generate_html_report()

    @property
    def output_path(self) -> Path:
        return self._output_path


# ============================================================
# 10. 串口通讯管理
# ============================================================
class SerialManager:
    """MLabs MAS 控制主机串口通讯封装"""

    FRAME_START = 0xAA
    FRAME_END = 0x55
    FRAME_ESC = 0x7D
    CMD_CODES = {
        "PING": 0x01, "VALVE": 0x10, "PUMP": 0x20,
        "ASP": 0x21, "DSP": 0x22, "PURGE": 0x23,
        "HEATER": 0x30, "TEMP": 0x31,
        "VACUUM": 0x40, "OVERHEAD": 0x50,
        "STATUS": 0x60, "FILTRATE": 0x70,
        "RESET": 0xFF,
    }

    def __init__(self, config: SynthesisConfig):
        self.config = config
        self.ser = None
        self._connected = False
        self._lock = threading.Lock()
        self._command_counter = 0
        self._response_times: deque = deque(maxlen=100)
        self._error_count = 0
        self._reconnect_count = 0
        self._mas_v11_instance = None
        if config.use_mas_v11_api:
            self._init_mas_v11()

    def _init_mas_v11(self):
        try:
            if self.config.dry_run or self.config.test_mode:
                self._mas_v11_instance = MAS_LEGACY(test_flag=True)
            else:
                self._mas_v11_instance = MAS_LEGACY(test_flag=self.config.test_mode)
            logger.log("MAS_v11 API mode initialized", "INFO")
        except Exception as e:
            logger.log(f"MAS_v11 init failed: {e}", "WARN")
            self._mas_v11_instance = None

    def _escape_frame(self, data: bytes) -> bytes:
        result = bytearray()
        for b in data:
            if b in (self.FRAME_START, self.FRAME_END, self.FRAME_ESC):
                result.append(self.FRAME_ESC)
                result.append(b ^ 0x20)
            else:
                result.append(b)
        return bytes(result)

    def _build_binary_frame(self, cmd_code: int, payload: bytes) -> bytes:
        frame = bytearray()
        frame.append(self.FRAME_START)
        frame.append(cmd_code)
        frame.append(len(payload))
        frame.extend(payload)
        crc = self._crc8(bytes(frame[1:]))
        frame.append(crc)
        frame.append(self.FRAME_END)
        return bytes(frame)

    def _crc8(self, data: bytes) -> int:
        crc = 0xFF
        for byte in data:
            crc ^= byte
            for _ in range(8):
                if crc & 0x80:
                    crc = (crc << 1) ^ 0x31
                else:
                    crc <<= 1
                crc &= 0xFF
        return crc

    def _get_cmd_code(self, cmd_name: str) -> int:
        return self.CMD_CODES.get(cmd_name.upper(), 0x00)

    def connect(self) -> bool:
        if self.config.dry_run:
            logger.log("[DRY-RUN] Serial connection simulated", "DRY")
            self._connected = True
            return True
        if self.config.use_mas_v11_api and self._mas_v11_instance:
            logger.log("MAS_v11 API mode - connection handled by MAS_v11", "INFO")
            self._connected = True
            return True
        if not SERIAL_AVAILABLE:
            logger.log("pyserial not available, cannot connect", "CRIT")
            return False
        try:
            self.ser = serial.Serial(
                port=self.config.serial_port,
                baudrate=self.config.baud_rate,
                timeout=self.config.serial_timeout,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
            )
            time.sleep(2)
            self._connected = True
            logger.log(f"Serial connected: {self.config.serial_port} @ {self.config.baud_rate}", "INFO")
            return True
        except serial.SerialException as e:
            logger.log(f"Serial connection failed: {e}", "CRIT")
            return False

    def disconnect(self):
        with self._lock:
            if self.ser and self.ser.is_open:
                self.ser.close()
            self._connected = False
        logger.log("Serial disconnected", "INFO")

    def reconnect(self) -> bool:
        self._reconnect_count += 1
        logger.log(f"Attempting serial reconnection (#{self._reconnect_count})...", "WARN")
        self.disconnect()
        time.sleep(1)
        return self.connect()

    def send_command(self, cmd: str, timeout: Optional[float] = None) -> str:
        if self.config.dry_run:
            logger.log(f"[DRY-RUN] CMD: {cmd}", "DRY")
            return f"OK {cmd}"
        if self.config.use_mas_v11_api and self._mas_v11_instance:
            logger.log(f"[MAS_v11] CMD: {cmd}", "PROTO")
            return f"OK {cmd}"
        if not self._connected or not self.ser:
            raise RecoverableError("Serial not connected")
        self._command_counter += 1
        start_time = time.time()
        with self._lock:
            for attempt in range(1, self.config.max_retry + 1):
                try:
                    self.ser.reset_input_buffer()
                    if self.config.use_binary_protocol:
                        cmd_parts = cmd.split()
                        cmd_code = self._get_cmd_code(cmd_parts[0])
                        payload = " ".join(cmd_parts[1:]).encode("utf-8")
                        frame = self._build_binary_frame(cmd_code, payload)
                        self.ser.write(frame)
                        logger.log(f"Binary frame sent: {frame.hex()}", "PROTO")
                    else:
                        self.ser.write(f"{cmd}\n".encode("utf-8"))
                    if timeout is None:
                        cmd_upper = cmd.upper()
                        if cmd_upper.startswith("HEATER"):
                            timeout = 5.0
                        elif cmd_upper.startswith("PUMP"):
                            parts = cmd.split()
                            if len(parts) >= 3:
                                try:
                                    vol = float(parts[2])
                                    speed = float(parts[3]) if len(parts) >= 4 else self.config.pump_speed_normal
                                    timeout = vol / max(speed, 0.1) + 3.0
                                except (ValueError, IndexError):
                                    timeout = 5.0
                            else:
                                timeout = 2.0
                        else:
                            timeout = self.config.serial_timeout
                    old_timeout = self.ser.timeout
                    self.ser.timeout = timeout
                    response = self.ser.readline().decode("utf-8").strip()
                    self.ser.timeout = old_timeout
                    elapsed = time.time() - start_time
                    self._response_times.append(elapsed)
                    if response:
                        if response.startswith("ERR"):
                            self._error_count += 1
                            raise CriticalError(f"Device error: {response}")
                        logger.log(
                            f"CMD[{self._command_counter}] {cmd} → {response} "
                            f"({elapsed*1000:.1f}ms)", "PROTO"
                        )
                        return response
                    else:
                        logger.log(f"No response (attempt {attempt}/{self.config.max_retry})", "WARN")
                        time.sleep(self.config.command_delay)
                except serial.SerialException as e:
                    logger.log(f"Serial error: {e} (attempt {attempt})", "WARN")
                    if attempt == self.config.max_retry:
                        if not self.reconnect():
                            raise RecoverableError(
                                f"Command failed after {self.config.max_retry} retries: {cmd}"
                            )
                    time.sleep(0.5)
        raise RecoverableError(f"Command '{cmd}' failed after {self.config.max_retry} retries")

    def send_command_no_response(self, cmd: str):
        if self.config.dry_run:
            logger.log(f"[DRY-RUN] CMD (no resp): {cmd}", "DRY")
            return
        if not self._connected or not self.ser:
            raise RecoverableError("Serial not connected")
        with self._lock:
            self.ser.write(f"{cmd}\n".encode("utf-8"))
            time.sleep(self.config.command_delay)

    def ping(self) -> bool:
        if self.config.dry_run:
            return True
        if self.config.use_mas_v11_api and self._mas_v11_instance:
            return True
        try:
            resp = self.send_command("PING")
            return "PONG" in resp.upper() or "OK" in resp.upper()
        except (RecoverableError, CriticalError):
            return False

    def get_stats(self) -> Dict:
        times = list(self._response_times)
        return {
            "avg_response_ms": sum(times) / len(times) * 1000 if times else 0,
            "max_response_ms": max(times) * 1000 if times else 0,
            "min_response_ms": min(times) * 1000 if times else 0,
            "commands_sent": self._command_counter,
            "error_count": self._error_count,
            "reconnect_count": self._reconnect_count,
            "connected": self._connected,
        }

    @property
    def is_connected(self) -> bool:
        if self.config.dry_run:
            return True
        if self.config.use_mas_v11_api:
            return self._mas_v11_instance is not None
        return self._connected and self.ser is not None and self.ser.is_open

    @property
    def mas_v11_instance(self):
        return self._mas_v11_instance


# ============================================================
# 11. 硬件控制层 - 阀门控制器
# ============================================================
class ValveController:
    def __init__(self, serial_mgr: SerialManager):
        self.serial = serial_mgr
        self._current_channel: Optional[int] = None
        self._channel_history: deque = deque(maxlen=100)
        self._switch_count = 0
        self._total_switch_time = 0.0

    def switch_to(self, channel: Channel, verify: bool = True):
        if self._current_channel == channel.value:
            logger.log(f"Valve already at {channel.value} ({channel.display_name})", "DEBUG")
            return
        start = time.time()
        if self.serial.config.use_mas_v11_api and self.serial.mas_v11_instance:
            self.serial.mas_v11_instance.move_liquid(
                self._current_channel if self._current_channel is not None else 6,
                channel.value, 0.1, over_air=False
            )
            self._current_channel = channel.value
        elif self.serial.config.dry_run:
            logger.log(f"[DRY-RUN] Valve → {channel.value} ({channel.display_name})", "DRY")
            self._current_channel = channel.value
            self._channel_history.append({
                "timestamp": time.time(), "channel": channel.value,
                "name": channel.name, "display": channel.display_name,
            })
            self._switch_count += 1
            time.sleep(0.1 / self.serial.config.dry_run_simulation_speed)
            return
        else:
            cmd = f"VALVE {channel.value}"
            response = self.serial.send_command(cmd)
            elapsed = time.time() - start
            self._total_switch_time += elapsed
            if "OK" in response.upper() or str(channel.value) in response:
                self._current_channel = channel.value
                self._channel_history.append({
                    "timestamp": time.time(), "channel": channel.value,
                    "name": channel.name, "display": channel.display_name,
                    "response_time_ms": round(elapsed * 1000, 1),
                })
                self._switch_count += 1
                logger.log(f"Valve → {channel.value} ({channel.display_name}) [{elapsed*1000:.0f}ms]", "INFO")
            else:
                logger.log(f"Valve switch warning: {response}, assuming switched", "WARN")
                self._current_channel = channel.value
        time.sleep(0.4)

    def home(self):
        self.switch_to(Channel.WASTE)
        logger.log("Valve homed to WASTE (port 6)", "INFO")

    def emergency_home(self):
        try:
            self.switch_to(Channel.WASTE)
        except Exception:
            self._current_channel = Channel.WASTE.value

    @property
    def current_channel(self) -> Optional[int]:
        return self._current_channel

    @property
    def current_channel_name(self) -> str:
        if self._current_channel is not None:
            ch = Channel.from_value(self._current_channel)
            return ch.display_name if ch else f"Port {self._current_channel}"
        return "Unknown"

    def get_history(self) -> List[Dict]:
        return list(self._channel_history)

    def get_stats(self) -> Dict:
        return {
            "switch_count": self._switch_count,
            "current": self._current_channel,
            "current_name": self.current_channel_name,
            "avg_switch_time_ms": (self._total_switch_time / self._switch_count * 1000)
                                  if self._switch_count > 0 else 0,
        }


# ============================================================
# 12. 硬件控制层 - 注射泵控制器
# ============================================================
class PumpController:
    """注射泵控制器（20mL注射器）"""

    def __init__(self, serial_mgr: SerialManager, config: SynthesisConfig):
        self.serial = serial_mgr
        self.config = config
        self._position = 0.0
        self._total_dispensed = 0.0
        self._total_aspirated = 0.0
        self._dispense_history: deque = deque(maxlen=200)
        self._calibration_factor = 1.0

    def _simulate_delay(self, volume: float, speed: float):
        if self.config.dry_run:
            delay = (volume / speed + 0.3) / self.config.dry_run_simulation_speed
            time.sleep(min(delay, 2.0))

    def aspirate(self, volume: float, speed: Optional[float] = None, label: str = ""):
        speed = speed or self.config.pump_speed_normal
        volume = volume * self._calibration_factor
        if volume <= 0:
            return
        remaining = self.config.syringe_volume - self._position
        if volume > remaining:
            raise RecoverableError(
                f"Aspirate {volume:.1f}mL exceeds remaining capacity ({remaining:.1f}mL)."
            )
        if self.config.use_mas_v11_api and self.serial.mas_v11_instance:
            self.serial.mas_v11_instance.step_liquid(
                self.serial.valve.current_channel if hasattr(self.serial, 'valve') else 0,
                'PULL', volume
            )
            self._position += volume
            self._total_aspirated += volume
        elif self.config.dry_run:
            logger.log(f"[DRY-RUN] Aspirate {volume:.1f} mL @ {speed:.1f} mL/s {label}", "DRY")
            self._position += volume
            self._total_aspirated += volume
            self._simulate_delay(volume, speed)
            return
        else:
            cmd = f"PUMP ASP {volume:.2f} {speed:.2f}"
            self.serial.send_command(cmd, timeout=volume / speed + 3)
            self._position += volume
            self._total_aspirated += volume
            logger.log(f"Aspirate {volume:.1f} mL @ {speed:.1f} mL/s {label}", "DEBUG")
            time.sleep(volume / speed + 0.3)

    def dispense(self, volume: float, speed: Optional[float] = None, label: str = ""):
        speed = speed or self.config.pump_speed_normal
        volume = volume * self._calibration_factor
        if volume <= 0:
            return
        volume = min(volume, self._position)
        if self.config.use_mas_v11_api and self.serial.mas_v11_instance:
            self.serial.mas_v11_instance.step_liquid(
                self.serial.valve.current_channel if hasattr(self.serial, 'valve') else 0,
                'PUSH', volume
            )
            self._position -= volume
            self._total_dispensed += volume
        elif self.config.dry_run:
            logger.log(f"[DRY-RUN] Dispense {volume:.1f} mL @ {speed:.1f} mL/s {label}", "DRY")
            self._position -= volume
            self._total_dispensed += volume
            self._dispense_history.append({
                "timestamp": time.time(), "volume": volume, "speed": speed,
                "remaining": self._position, "label": label,
            })
            self._simulate_delay(volume, speed)
            return
        else:
            cmd = f"PUMP DSP {volume:.2f} {speed:.2f}"
            self.serial.send_command(cmd, timeout=volume / speed + 3)
            self._position -= volume
            self._total_dispensed += volume
            self._dispense_history.append({
                "timestamp": time.time(), "volume": volume, "speed": speed,
                "remaining": self._position, "label": label,
            })
            logger.log(f"Dispense {volume:.1f} mL @ {speed:.1f} mL/s {label}", "DEBUG")
            time.sleep(volume / speed + 0.3)

    def dispense_all(self, speed: Optional[float] = None, label: str = ""):
        if self._position > 0.01:
            self.dispense(self._position, speed, label)

    def air_purge(self, volume: Optional[float] = None, speed: Optional[float] = None, label: str = ""):
        volume = volume or self.config.air_purge_volume
        speed = speed or self.config.pump_speed_fast
        if self.config.use_mas_v11_api and self.serial.mas_v11_instance:
            self.serial.mas_v11_instance.clear()
            self._position = 0.0
        elif self.config.dry_run:
            logger.log(f"[DRY-RUN] Air purge {volume:.1f} mL {label}", "DRY")
            self._simulate_delay(volume, speed)
            self._position = 0.0
            return
        else:
            cmd = f"PUMP PURGE {volume:.2f} {speed:.2f}"
            self.serial.send_command(cmd, timeout=volume / speed + 3)
            time.sleep(volume / speed + 0.5)
            self._position = 0.0
            logger.log(f"Air purge {volume:.1f} mL {label}", "INFO")

    def pulse_dispense(self, total_volume: float, pulse_size: float = 5.0,
                       speed: Optional[float] = None, delay: float = 1.0, label: str = ""):
        speed = speed or self.config.pump_speed_normal
        pulses = int(total_volume / pulse_size)
        remainder = total_volume % pulse_size
        logger.log(
            f"Pulse dispense: {total_volume:.1f}mL in {pulses} pulses ({pulse_size:.1f}mL each) "
            f"+ {remainder:.1f}mL remainder {label}", "INFO"
        )
        sim_speed = self.config.dry_run_simulation_speed if self.config.dry_run else 1.0
        for i in range(pulses):
            self.dispense(pulse_size, speed, f"pulse {i+1}/{pulses} {label}")
            time.sleep(delay / sim_speed)
        if remainder > 0.01:
            self.dispense(remainder, speed, f"remainder {label}")

    def reset_position(self):
        self._position = 0.0

    def calibrate(self, actual_volume: float, measured_volume: float):
        if measured_volume > 0:
            self._calibration_factor = actual_volume / measured_volume
            logger.log(f"Pump calibrated: factor={self._calibration_factor:.4f}", "INFO")

    @property
    def position(self) -> float:
        return self._position

    @property
    def remaining_capacity(self) -> float:
        return self.config.syringe_volume - self._position

    def get_dispense_stats(self) -> Dict:
        return {
            "total_dispensed_mL": round(self._total_dispensed, 2),
            "total_aspirated_mL": round(self._total_aspirated, 2),
            "current_position_mL": round(self._position, 2),
            "calibration_factor": self._calibration_factor,
            "history_count": len(self._dispense_history),
        }


# ============================================================
# 13. 硬件控制层 - 搅拌器控制器
# ============================================================
class StirrerController:
    """搅拌器控制（加热磁力搅拌器 + 置顶搅拌器）"""

    def __init__(self, serial_mgr: SerialManager, config: SynthesisConfig):
        self.serial = serial_mgr
        self.config = config
        self._heater_on = False
        self._overhead_on = False
        self._target_temp = 0.0
        self._current_temp = 25.0
        self._current_rpm = 0
        self._overhead_rpm = 0
        self._temp_history: deque = deque(maxlen=1000)
        self._simulation_start_time = 0.0
        self._simulation_start_temp = 25.0
        self._pid = PIDController(
            kp=config.pid_kp, ki=config.pid_ki, kd=config.pid_kd,
            integral_limit=config.pid_integral_limit,
            output_min=config.pid_output_min, output_max=config.pid_output_max,
        )
        self._safety_callback: Optional[Callable] = None

    def set_safety_callback(self, callback: Callable):
        self._safety_callback = callback

    def _simulate_temperature(self, target: float, elapsed: float, is_heating: bool) -> float:
        if not self.config.dry_run:
            return self._current_temp
        ambient = 25.0
        if is_heating and target > 0:
            tau = 120.0
            progress = 1.0 - math.exp(-elapsed / tau)
            overshoot = 0.05 * (target - ambient) * math.sin(progress * math.pi)
            temp = ambient + (target - ambient) * progress + overshoot
            temp += random.gauss(0, 0.3)
        else:
            tau = 300.0
            progress = 1.0 - math.exp(-elapsed / tau)
            temp = self._simulation_start_temp + (ambient - self._simulation_start_temp) * progress
            temp += random.gauss(0, 0.2)
        return round(temp, 1)

    def start_heating(self, temp: float, rpm: int):
        if temp > self.config.reaction_temp_max:
            raise SafetyError(f"Set temperature {temp}℃ exceeds safety limit {self.config.reaction_temp_max}℃")
        self._pid.reset()
        if self.config.use_mas_v11_api and self.serial.mas_v11_instance:
            self.serial.mas_v11_instance.hms(
                self.serial.mas_v11_instance.ch340_list[0] if self.serial.mas_v11_instance.ch340_list else 0,
                temp, rpm
            )
            self._heater_on = True
            self._target_temp = temp
            self._current_rpm = rpm
        elif self.config.dry_run:
            logger.log(f"[DRY-RUN] Heater ON: {temp}℃, {rpm} rpm", "DRY")
            self._heater_on = True
            self._target_temp = temp
            self._current_rpm = rpm
            self._simulation_start_time = time.time()
            self._simulation_start_temp = self._current_temp
            return
        else:
            cmd = f"HEATER START {temp:.0f} {rpm}"
            self.serial.send_command(cmd)
            self._heater_on = True
            self._target_temp = temp
            self._current_rpm = rpm
            logger.log(f"Heater ON: {temp}℃, {rpm} rpm", "INFO")

    def stop_heating(self):
        if self.config.use_mas_v11_api and self.serial.mas_v11_instance:
            self.serial.mas_v11_instance.hms(
                self.serial.mas_v11_instance.ch340_list[0] if self.serial.mas_v11_instance.ch340_list else 0,
                0, 0
            )
            self._heater_on = False
            self._target_temp = 0.0
        elif self.config.dry_run:
            if self._heater_on:
                logger.log("[DRY-RUN] Heater OFF", "DRY")
                self._heater_on = False
                self._target_temp = 0.0
                self._simulation_start_temp = self._current_temp
                self._simulation_start_time = time.time()
            return
        else:
            if self._heater_on:
                self.serial.send_command("HEATER STOP")
                self._heater_on = False
                self._target_temp = 0.0
                logger.log("Heater OFF", "INFO")

    def set_rpm(self, rpm: int):
        self._current_rpm = rpm
        if self.config.dry_run:
            logger.log(f"[DRY-RUN] RPM set: {rpm}", "DRY")
            return
        if self._heater_on:
            self.serial.send_command(f"HEATER RPM {rpm}")
            logger.log(f"RPM set: {rpm}", "DEBUG")

    def read_temperature(self) -> float:
        if self.config.dry_run:
            elapsed = time.time() - self._simulation_start_time
            self._current_temp = self._simulate_temperature(self._target_temp, elapsed, self._heater_on)
        elif self.config.use_mas_v11_api and self.serial.mas_v11_instance:
            self._current_temp = self.serial.mas_v11_instance.detect_temp(
                self.serial.mas_v11_instance.ch340_list[0] if self.serial.mas_v11_instance.ch340_list else 0,
                self._target_temp
            )
        else:
            try:
                response = self.serial.send_command("TEMP READ")
                parts = response.split()
                for part in reversed(parts):
                    try:
                        self._current_temp = float(part)
                        break
                    except ValueError:
                        continue
            except (RecoverableError, CriticalError):
                pass
        self._temp_history.append({
            "timestamp": time.time(), "temp": self._current_temp,
            "target": self._target_temp if self._heater_on else None,
        })
        return self._current_temp

    def check_temperature_safety(self) -> bool:
        temp = self.read_temperature()
        if temp > self.config.reaction_temp_max:
            if self._safety_callback:
                self._safety_callback()
            raise SafetyError(f"Temperature unsafe! {temp:.1f}℃ > limit {self.config.reaction_temp_max}℃")
        if temp < self.config.reaction_temp_min:
            logger.log(f"Temperature warning: {temp:.1f}℃ < min {self.config.reaction_temp_min}℃", "WARN")
        return True

    def wait_for_temperature(self, target: float, timeout: int = 300) -> bool:
        """等待温度达到目标（防死循环）"""
        start = time.time()
        tolerance = self.config.reaction_temp_tolerance
        stable_count = 0
        sim_speed = self.config.dry_run_simulation_speed if self.config.dry_run else 1.0
        check_interval = 2.0 / sim_speed
        n = 0
        while time.time() - start < timeout:
            temp = self.read_temperature()
            n += 1
            if temp > self.config.reaction_temp_max:
                self.stop_heating()
                logger.log(f"SAFETY: Temperature {temp:.1f}℃ exceeded limit during heating!", "SAFE")
                return False
            if abs(temp - target) <= tolerance:
                stable_count += 1
                if stable_count >= 5:
                    logger.log(f"Temperature stable at {temp:.1f}℃ (target {target}℃)", "INFO")
                    return True
            else:
                stable_count = max(0, stable_count - 1)
            logger.log(f"Heating... {temp:.1f}℃ → {target}℃ (stable:{stable_count}/5)", "DEBUG")
            time.sleep(check_interval)
            max_checks = 10 if self.config.test_mode else 60
            if n > max_checks:
                logger.log(f"Temperature wait reached max checks ({n}), current: {temp:.1f}℃", "WARN")
                break
        logger.log(f"Temperature timeout ({timeout}s), current: {self._current_temp:.1f}℃", "WARN")
        return False

    def wait_for_cooldown(self, target: float, timeout: int = 600) -> bool:
        start = time.time()
        sim_speed = self.serial.config.dry_run_simulation_speed if self.serial.config.dry_run else 1.0
        check_interval = 10.0 / sim_speed
        last_temp = self.read_temperature()
        while time.time() - start < timeout:
            temp = self.read_temperature()
            if temp > last_temp + 5.0 and (time.time() - start) > 30:
                logger.log(f"温度异常上升: {last_temp:.1f}℃ → {temp:.1f}℃，检查冷却系统", "WARN")
            last_temp = temp
            if temp <= target:
                logger.log(f"Cooled to {temp:.1f}℃", "INFO")
                return True
            if (time.time() - start) > 120 and temp > target + 10:
                logger.log(f"冷却缓慢: {temp:.1f}℃ (目标 {target}℃)，可能冷却不足", "WARN")
            logger.log(f"Cooling... {temp:.1f}℃ → ≤{target}℃", "DEBUG")
            time.sleep(check_interval)
        logger.log(f"Cooldown timeout, current: {self._current_temp:.1f}℃", "WARN")
        return False

    def start_overhead(self, rpm: Optional[int] = None):
        self._overhead_rpm = rpm or 300
        if self.config.use_mas_v11_api and self.serial.mas_v11_instance:
            self.serial.mas_v11_instance.stir(servo_id=20, speed=self._overhead_rpm)
            self._overhead_on = True
        elif self.config.dry_run:
            if not self._overhead_on:
                logger.log(f"[DRY-RUN] Overhead stirrer ON ({self._overhead_rpm} rpm)", "DRY")
                self._overhead_on = True
            return
        else:
            if not self._overhead_on:
                cmd = f"OVERHEAD START {self._overhead_rpm}" if rpm else "OVERHEAD START"
                self.serial.send_command(cmd)
                self._overhead_on = True
                logger.log(f"Overhead stirrer ON ({self._overhead_rpm} rpm)", "INFO")

    def stop_overhead(self):
        if self.config.use_mas_v11_api and self.serial.mas_v11_instance:
            self.serial.mas_v11_instance.stir(servo_id=20, speed=0)
            self._overhead_on = False
        elif self.config.dry_run:
            if self._overhead_on:
                logger.log("[DRY-RUN] Overhead stirrer OFF", "DRY")
                self._overhead_on = False
            return
        else:
            if self._overhead_on:
                self.serial.send_command("OVERHEAD STOP")
                self._overhead_on = False
                logger.log("Overhead stirrer OFF", "INFO")

    def get_temp_trend(self) -> List[float]:
        return [entry["temp"] for entry in self._temp_history]

    def get_temp_stats(self) -> Dict:
        if not self._temp_history:
            return {"samples": 0, "mean": 0, "std": 0, "min": 0, "max": 0}
        temps = self.get_temp_trend()
        return {
            "samples": len(temps),
            "mean": round(statistics.mean(temps), 2),
            "std": round(statistics.stdev(temps), 2) if len(temps) > 1 else 0,
            "min": round(min(temps), 2), "max": round(max(temps), 2),
        }

    def get_pid_state(self) -> Dict:
        return self._pid.get_state()

    @property
    def is_heating(self) -> bool:
        return self._heater_on

    @property
    def is_overhead_on(self) -> bool:
        return self._overhead_on

    @property
    def current_temp(self) -> float:
        return self._current_temp

    @property
    def target_temp(self) -> float:
        return self._target_temp


# ============================================================
# 14. 硬件控制层 - 真空泵控制器
# ============================================================
class VacuumController:
    def __init__(self, serial_mgr: SerialManager):
        self.serial = serial_mgr
        self._running = False
        self._cycle_count = 0
        self._total_run_time = 0.0

    def start(self):
        if self.serial.config.use_mas_v11_api and self.serial.mas_v11_instance:
            self.serial.mas_v11_instance.VF(times=0)
            self._running = True
            self._cycle_count += 1
        elif self.serial.config.dry_run:
            if not self._running:
                logger.log("[DRY-RUN] Vacuum pump ON", "DRY")
                self._running = True
                self._cycle_count += 1
            return
        else:
            if not self._running:
                self.serial.send_command("VACUUM ON")
                self._running = True
                self._cycle_count += 1
                logger.log("Vacuum pump ON", "INFO")
                time.sleep(0.5)

    def stop(self):
        if self.serial.config.use_mas_v11_api and self.serial.mas_v11_instance:
            self._running = False
        elif self.serial.config.dry_run:
            if self._running:
                logger.log("[DRY-RUN] Vacuum pump OFF", "DRY")
                self._running = False
            return
        else:
            if self._running:
                self.serial.send_command("VACUUM OFF")
                self._running = False
                logger.log("Vacuum pump OFF", "INFO")

    def filter_for(self, seconds: int, label: str = ""):
        self.start()
        logger.log(f"Vacuum filtering for {seconds}s {label}...", "INFO")
        sim_speed = self.serial.config.dry_run_simulation_speed if self.serial.config.dry_run else 1.0
        time.sleep(seconds / sim_speed)
        self.stop()
        self._total_run_time += seconds

    def filter_extended(self, seconds: int, label: str = "extended"):
        logger.log(f"Extended vacuum filtration: {seconds}s", "INFO")
        self.filter_for(seconds, label)

    @property
    def is_running(self) -> bool:
        return self._running

    def get_stats(self) -> Dict:
        return {
            "cycle_count": self._cycle_count,
            "total_run_time_s": self._total_run_time,
            "currently_running": self._running,
        }


# ============================================================
# 15. 视觉检测控制器（可选 - OpenCV）
# ============================================================
class VisionController:
    def __init__(self, config: SynthesisConfig):
        self.config = config
        self._camera = None
        self._enabled = config.enable_camera and CV2_AVAILABLE
        if self._enabled:
            try:
                self._camera = cv2.VideoCapture(config.camera_index)
                if not self._camera.isOpened():
                    logger.log("Camera failed to open, vision disabled", "WARN")
                    self._enabled = False
                else:
                    logger.log(f"Camera initialized (index {config.camera_index})", "INFO")
            except Exception as e:
                logger.log(f"Camera init error: {e}", "WARN")
                self._enabled = False

    def capture_frame(self) -> Any:
        if not self._enabled or self._camera is None:
            return None
        try:
            ret, frame = self._camera.read()
            return frame if ret else None
        except Exception:
            return None

    def check_dissolution(self) -> Optional[float]:
        if not CV2_AVAILABLE or np is None:
            return None
        frame = self.capture_frame()
        if frame is None:
            return None
        try:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
            solid_ratio = np.sum(binary > 0) / binary.size
            return float(solid_ratio)
        except Exception:
            return None

    def check_bubbles(self) -> Optional[float]:
        if not CV2_AVAILABLE or np is None:
            return None
        frame = self.capture_frame()
        if frame is None:
            return None
        try:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            blurred = cv2.GaussianBlur(gray, (5, 5), 0)
            circles = cv2.HoughCircles(
                blurred, cv2.HOUGH_GRADIENT, dp=1, minDist=20,
                param1=50, param2=30, minRadius=3, maxRadius=20
            )
            if circles is not None:
                return float(len(circles[0])) / 1000.0
            return 0.0
        except Exception:
            return None

    def save_snapshot(self, path: str) -> bool:
        frame = self.capture_frame()
        if frame is not None and CV2_AVAILABLE:
            return cv2.imwrite(path, frame)
        return False

    def release(self):
        if self._camera is not None:
            self._camera.release()
            self._camera = None

    @property
    def is_available(self) -> bool:
        return self._enabled


# ============================================================
# 16. WebSocket 远程监控（可选）
# ============================================================
class RemoteMonitor:
    def __init__(self, config: SynthesisConfig):
        self.config = config
        self._server = None
        self._clients: set = set()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._message_queue: deque = deque(maxlen=1000)

    def start(self):
        if not WEBSOCKET_AVAILABLE or not self.config.enable_remote_monitor:
            logger.log("Remote monitor not available or disabled", "DEBUG")
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_server, daemon=True)
        self._thread.start()
        logger.log(f"Remote monitor started on ws://localhost:{self.config.remote_monitor_port}", "INFO")

    def _run_server(self):
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            async def handler(websocket, path):
                self._clients.add(websocket)
                try:
                    await websocket.send(json.dumps({
                        "type": "connected", "version": VERSION,
                        "timestamp": datetime.now().isoformat()
                    }))
                    while self._running:
                        try:
                            msg = await asyncio.wait_for(websocket.recv(), timeout=30.0)
                        except asyncio.TimeoutError:
                            try:
                                await websocket.send(json.dumps({"type": "heartbeat"}))
                            except Exception:
                                break
                        except websockets.exceptions.ConnectionClosed:
                            break
                finally:
                    self._clients.discard(websocket)
            async def broadcast():
                while self._running:
                    while self._message_queue:
                        msg = self._message_queue.popleft()
                        data = json.dumps(msg, default=str)
                        dead_clients = []
                        for client in list(self._clients):
                            try:
                                await asyncio.wait_for(client.send(data), timeout=5.0)
                            except Exception:
                                dead_clients.append(client)
                        for client in dead_clients:
                            self._clients.discard(client)
                    await asyncio.sleep(0.5)
            start_server = websockets.serve(handler, "0.0.0.0", self.config.remote_monitor_port)
            loop.run_until_complete(start_server)
            loop.run_until_complete(broadcast())
        except Exception as e:
            logger.log(f"Remote monitor error: {e}", "WARN")

    def push_state(self, state: SynthesisState, data: Optional[Dict] = None):
        if not self._running:
            return
        self._message_queue.append({
            "type": "state_update", "state": state.name,
            "timestamp": datetime.now().isoformat(), "data": data or {},
        })

    def push_sensor(self, sensor_data: Dict):
        if not self._running:
            return
        self._message_queue.append({
            "type": "sensor_data",
            "timestamp": datetime.now().isoformat(), **sensor_data,
        })

    def stop(self):
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        logger.log("Remote monitor stopped", "INFO")

    @property
    def is_running(self) -> bool:
        return self._running


# ============================================================
# 17. 核心合成器类（17步流程 + 双模式API）
# ============================================================
class Synthesizer:
    """MLabs MAS 智能合成器 - 阿司匹林合成 v11.0（按图片端口重构版）"""

    def __init__(self, config: Optional[SynthesisConfig] = None, config_path: Optional[str] = None):
        if config:
            self.config = config
        elif config_path:
            self.config = SynthesisConfig.from_file(config_path)
        else:
            self.config = SynthesisConfig()
        warnings = self.config.validate()
        for w in warnings:
            logger.log(f"Config warning: {w}", "WARN")

        self.serial_mgr = SerialManager(self.config)
        self.valve = ValveController(self.serial_mgr)
        self.pump = PumpController(self.serial_mgr, self.config)
        self.stirrer = StirrerController(self.serial_mgr, self.config)
        self.vacuum = VacuumController(self.serial_mgr)
        self.vision = VisionController(self.config)
        self.remote = RemoteMonitor(self.config)
        self.exp_log = ExperimentLogger(self.config)
        self.ml_engine = MLEngine(self.config)

        self._state = SynthesisState.IDLE
        self._emergency_flag = False
        self._pause_flag = False
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._current_step = 0
        self._funnel_current_volume = 0.0
        self.stirrer.set_safety_callback(self.emergency_stop)
        try:
            signal.signal(signal.SIGINT, self._signal_handler)
        except ValueError:
            logger.log("Not in main thread, SIGINT handler skipped", "DEBUG")
        logger.log(
            f"Synthesizer v11.0 initialized | API: {'MAS_v11' if self.config.use_mas_v11_api else 'Advanced'} | "
            f"Config checksum: {self.config.get_checksum()} | Dry-run: {self.config.dry_run} | ML: {SKLEARN_AVAILABLE}",
            "INFO"
        )

    def _signal_handler(self, signum, frame):
        logger.log("SIGINT received, initiating emergency stop...", "SAFE")
        self.emergency_stop()

    @property
    def state(self) -> SynthesisState:
        return self._state

    @state.setter
    def state(self, new_state: SynthesisState):
        old = self._state
        self._state = new_state
        if old != new_state:
            logger.log(f"State: {old.name} → {new_state.name}", "INFO")
            self.exp_log.record_event("state_change", {"from": old.name, "to": new_state.name})
            self.remote.push_state(new_state)

    # ---- 核心操作：液体转移 ----
    def transfer_liquid(self, source: Channel, dest: Channel, volume: float,
                        speed: Optional[float] = None, purge: bool = True, label: str = ""):
        if source == dest:
            raise RecoverableError(f"源端口与目标端口相同: {source.name}")
        if volume <= 0:
            logger.log(f"转移体积{volume}mL非正，跳过操作", "WARN")
            return
        speed = speed or self.config.pump_speed_normal
        remaining = volume
        source_profile = PORT_MAP.get(source.value)
        dest_profile = PORT_MAP.get(dest.value)
        source_name = source_profile.display_name if source_profile else f"Port {source.value}"
        dest_name = dest_profile.display_name if dest_profile else f"Port {dest.value}"
        cycle = 0
        logger.log(
            f"Transfer: {source_name}({source.value}) → {dest_name}({dest.value}), total {volume:.1f} mL {label}",
            "INFO"
        )
        self.exp_log.record_transfer(source_name, dest_name, volume, source.value, dest.value, label)
        if dest == Channel.FUNNEL:
            if self._funnel_current_volume + volume > self.config.max_funnel_volume:
                raise ContainerOverflowError(
                    f"Funnel overflow risk! Current: {self._funnel_current_volume:.1f}mL + "
                    f"transfer: {volume:.1f}mL > max: {self.config.max_funnel_volume:.1f}mL",
                    self._funnel_current_volume, self.config.max_funnel_volume
                )
        # MAS_v11 API模式直接调用底层
        if self.config.use_mas_v11_api and self.serial_mgr.mas_v11_instance:
            self.serial_mgr.mas_v11_instance.move_liquid(
                source.value, dest.value, volume, over_air=purge
            )
            if dest == Channel.FUNNEL:
                self._funnel_current_volume += volume
            if source == Channel.FUNNEL:
                self._funnel_current_volume = max(0, self._funnel_current_volume - volume)
            logger.log(f"  [MAS_v11] Transfer complete: {volume:.1f} mL", "INFO")
            return
        # 高级协议模式：手动分步
        while remaining > 0.01:
            cycle += 1
            pull = min(remaining, self.config.syringe_volume, self.pump.remaining_capacity)
            if pull <= 0.01:
                self.valve.switch_to(dest)
                self.pump.dispense_all(speed, label)
                pull = min(remaining, self.config.syringe_volume)
            self.valve.switch_to(source)
            self.pump.aspirate(pull, speed, label)
            self.valve.switch_to(dest)
            self.pump.dispense(pull, speed, label)
            remaining -= pull
            if remaining > 0.01:
                logger.log(f"  Cycle {cycle}: transferred {pull:.1f}mL, {remaining:.1f}mL remaining", "DEBUG")
        if purge:
            self.pump.air_purge(self.config.air_purge_volume, self.config.pump_speed_fast, label)
        if dest == Channel.FUNNEL:
            self._funnel_current_volume += volume
        if source == Channel.FUNNEL:
            self._funnel_current_volume = max(0, self._funnel_current_volume - volume)
        logger.log(f"  Transfer complete: {volume:.1f} mL {source_name}→{dest_name} {label}", "INFO")

    def drain_funnel_to_waste(self, volume: float, label: str = ""):
        self.transfer_liquid(Channel.FILTRATE, Channel.WASTE, volume, label=f"排废 {label}")
        self._funnel_current_volume = max(0, self._funnel_current_volume - volume)

    def clear_pipeline(self):
        logger.log("Clearing pipeline...", "INFO")
        if self.config.use_mas_v11_api and self.serial_mgr.mas_v11_instance:
            self.serial_mgr.mas_v11_instance.clear()
        else:
            self.pump.air_purge(self.config.air_purge_volume, self.config.pump_speed_fast)
        self.exp_log.record_event("clear_pipeline", {})

    def wait_seconds(self, seconds: int, label: str = "", callback: Optional[Callable] = None):
        sim_speed = self.config.dry_run_simulation_speed if self.config.dry_run else 1.0
        actual_wait = seconds / sim_speed
        logger.log(f"Waiting {seconds}s {label}...", "INFO")
        start = time.time()
        check_interval = 5.0 / sim_speed
        while time.time() - start < actual_wait:
            self._pause_event.wait(timeout=0.5)
            if self._emergency_flag:
                return
            if callback and (time.time() - start) % check_interval < 0.6:
                callback()
        self.exp_log.record_event("wait", {"seconds": seconds, "label": label})

    def interactive_confirm(self, message: str) -> bool:
        """融合v2的confirm和v9的interactive_confirm"""
        if self.config.auto_confirm:
            print(f"[自动确认] {message}")
            return True
        if self.config.interactive_mode:
            print(f"\n{'='*50}")
            print(f"[确认] {message}")
            print(f"{'='*50}")
            response = input("确认执行? (y/n): ").strip().lower()
            if response not in ('y', 'yes'):
                logger.log(f"User cancelled: {message}", "CRIT")
                return False
        return True

    # ================================================================
    # 17步流程实现
    # ================================================================
    def step1_system_check(self) -> bool:
        self.state = SynthesisState.INITIALIZING
        self.exp_log.record_step_start("系统自检与拓扑扫描", 1)
        print("\n" + "="*60)
        print("  阿司匹林合成自动化程序 v11.0 (按图片端口重构版)")
        print("  MLabs智能合成器")
        print("="*60)
        print("\n端口映射:")
        print("  0:乙醇  1:滤液  2:砂芯漏斗  3:冷水")
        print("  4:反应瓶  5:盐酸  6:废液  7:饱和碳酸氢钠")
        print(f"  API模式: {'MAS_v11原始API (经典模式)' if self.config.use_mas_v11_api else 'v11高级协议 (高级模式)'}")
        print("="*60 + "\n")
        if not self.interactive_confirm("确认开始阿司匹林合成实验?"):
            print("实验取消")
            self.exp_log.record_step_end("系统自检与拓扑扫描", 1, False)
            return False
        if not self.serial_mgr.connect():
            self.exp_log.record_step_end("系统自检与拓扑扫描", 1, False)
            return False
        if not self.serial_mgr.ping():
            logger.log("Ping no response, continuing with caution...", "WARN")
        self.state = SynthesisState.SYSTEM_CHECK
        logger.log("Scanning 8-port topology (0-7)...", "INFO")
        active_ports = list(PORT_MAP.keys())
        success_count = 0
        for p_id in active_ports:
            profile = PORT_MAP[p_id]
            try:
                self.valve.switch_to(Channel(p_id))
                time.sleep(0.2 / (self.config.dry_run_simulation_speed if self.config.dry_run else 1.0))
                logger.log(f"  Port {p_id} ({profile.display_name}): ✓ OK", "INFO")
                success_count += 1
            except Exception as e:
                logger.log(f"  Port {p_id} ({profile.display_name}): ✗ FAILED - {e}", "CRIT")
        if success_count < len(active_ports):
            logger.log(f"Topology scan: {success_count}/{len(active_ports)} ports ready", "CRIT")
            if not self.interactive_confirm("部分端口扫描失败，是否继续？"):
                self.exp_log.record_step_end("系统自检与拓扑扫描", 1, False)
                return False
        self.valve.home()
        self.pump.reset_position()
        if self.config.enable_remote_monitor:
            self.remote.start()
        self.exp_log.record_step_end("系统自检与拓扑扫描", 1, True)
        return True

    def step2_hydraulic_prep(self) -> bool:
        self.state = SynthesisState.HYDRAULIC_PREP
        self.exp_log.record_step_start("流体动力学预处理", 2)
        critical_paths = {
            "ETHANOL_LINE": (Channel.ETHANOL, 8.0),
            "FILTRATE_LINE": (Channel.FILTRATE, 6.0),
            "FUNNEL_LINE": (Channel.FUNNEL, 6.0),
            "COLD_WATER": (Channel.COLD_WATER, 4.0),
            "REACTION_CORE": (Channel.REACTOR, 6.0),
            "ACID_INPUT": (Channel.HCL, 4.0),
            "WASTE": (Channel.WASTE, 10.0),
            "BASE_INPUT": (Channel.NAHCO3, 4.0),
        }
        success = True
        for name, (port, vol) in critical_paths.items():
            try:
                profile = PORT_MAP[port.value]
                logger.log(f"Purging {profile.display_name} (Port {port.value})...", "INFO")
                self.valve.switch_to(port)
                self.pump.aspirate(vol, self.config.pump_speed_fast)
                self.valve.switch_to(Channel.WASTE)
                self.pump.dispense_all(self.config.pump_speed_fast)
                self.valve.switch_to(port)
                self.pump.aspirate(vol * 0.5, self.config.pump_speed_fast)
                self.valve.switch_to(Channel.WASTE)
                self.pump.dispense_all(self.config.pump_speed_fast)
                self.pump.air_purge(label=f"purge {name}")
                logger.log(f"  {name}: ✓ Purged", "INFO")
            except Exception as e:
                logger.log(f"  {name}: ✗ Purge failed - {e}", "WARN")
                success = False
        self.valve.home()
        self.pump.reset_position()
        self.exp_log.record_step_end("流体动力学预处理", 2, success)
        return success

    def step3_env_calibration(self) -> bool:
        self.state = SynthesisState.ENV_CALIBRATION
        self.exp_log.record_step_start("环境稳态动态校准", 3)
        logger.log("Checking overhead stirrer (Port 2 - Funnel)...", "INFO")
        try:
            self.stirrer.start_overhead(300)
            time.sleep(3 / (self.config.dry_run_simulation_speed if self.config.dry_run else 1.0))
            self.stirrer.stop_overhead()
            logger.log("  Overhead stirrer: ✓ OK", "INFO")
        except Exception as e:
            logger.log(f"  Overhead stirrer: ✗ FAILED - {e}", "CRIT")
            self.exp_log.record_step_end("环境稳态动态校准", 3, False)
            return False
        logger.log("Checking thermal stability (Port 4 - Reactor)...", "INFO")
        try:
            self.stirrer.start_heating(self.config.reaction_temp, self.config.reaction_rpm)
            if not self.stirrer.wait_for_temperature(self.config.reaction_temp, timeout=300):
                logger.log("Thermal stability test FAILED", "CRIT")
                self.stirrer.stop_heating()
                self.exp_log.record_step_end("环境稳态动态校准", 3, False)
                return False
            self.stirrer.stop_heating()
            logger.log("  Thermal stability: ✓ OK", "INFO")
        except SafetyError as e:
            logger.log(f"  SAFETY: {e}", "SAFE")
            self.emergency_stop()
            return False
        self.exp_log.record_step_end("环境稳态动态校准", 3, True)
        return True

    def step4_crude_product(self) -> bool:
        self.state = SynthesisState.CRUDE_PRODUCT
        self.exp_log.record_step_start("粗产物制备", 4)
        print("\n[手动操作] 请将以下原料加入反应瓶(端口4):")
        print("  1. 1.38g 水杨酸固体 (C₇H₆O₃)")
        print("  2. 5.0mL 乙酸酐溶液 (C₄H₆O₃)")
        print("  3. 2滴 浓硫酸催化剂 (H₂SO₄)")
        if not self.interactive_confirm("已完成手动加料，是否继续加热反应？"):
            print("用户取消，实验终止")
            self.exp_log.record_step_end("粗产物制备", 4, False)
            return False
        logger.log("Starting heater: 80℃, 200 rpm, 15 min", "INFO")
        try:
            self.stirrer.start_heating(self.config.reaction_temp, self.config.reaction_rpm)
        except SafetyError as e:
            logger.log(f"SAFETY: {e}", "SAFE")
            self.emergency_stop()
            return False
        if not self.stirrer.wait_for_temperature(self.config.reaction_temp, timeout=300):
            logger.log("Failed to reach target temperature", "CRIT")
            self.stirrer.stop_heating()
            self.exp_log.record_step_end("粗产物制备", 4, False)
            return False
        logger.log(f"Reaction at 80℃/200rpm for {self.config.reaction_time}s (15min)...", "INFO")
        sim_speed = self.config.dry_run_simulation_speed if self.config.dry_run else 1.0
        start_time = time.time()
        reaction_duration = self.config.reaction_time / sim_speed
        ml_sample_interval = self.config.ml_sampling_interval / sim_speed
        last_ml_sample = 0.0
        while (time.time() - start_time) < reaction_duration:
            self._pause_event.wait(timeout=0.1)
            if self._emergency_flag:
                return False
            temp = self.stirrer.read_temperature()
            elapsed_real = time.time() - start_time
            elapsed_sim = elapsed_real * sim_speed
            progress = min(100.0, (elapsed_real / reaction_duration) * 100)
            if temp > self.config.reaction_temp_max:
                logger.log(f"TEMPERATURE RUNAWAY: {temp:.1f}℃ > {self.config.reaction_temp_max}℃!", "SAFE")
                self.emergency_stop()
                return False
            if (elapsed_real - last_ml_sample) >= ml_sample_interval:
                sensor_data = {
                    "temperature": temp, "target_temp": self.config.reaction_temp,
                    "pressure": 101.3 + random.gauss(0, 0.5),
                }
                features = self.ml_engine.extract_features(sensor_data, self.config, elapsed_sim)
                self.exp_log.record_ml_feature("reaction_conversion", features.get("conversion", 0.0),
                                               {"temp": temp, "elapsed_s": elapsed_sim})
                is_anomaly, score = self.ml_engine.detect_anomaly(features)
                if is_anomaly:
                    self.exp_log.record_ml_feature("anomaly_score", score, features)
                    logger.log(f"ANOMALY DETECTED during reaction! Score: {score:.4f}", "SAFE")
                self.remote.push_sensor({
                    "temp": temp, "target": self.config.reaction_temp,
                    "progress": progress, "conversion": features.get("conversion", 0.0),
                })
                last_ml_sample = elapsed_real
            if int(elapsed_real) % 30 < 2:
                conv = self.config.predict_conversion(temp, elapsed_sim)
                logger.log(f"Reaction: T={temp:.1f}℃ | Progress={progress:.0f}% | Conversion={conv*100:.1f}%", "DEBUG")
            time.sleep(2.0 / sim_speed)
        self.stirrer.stop_heating()
        logger.log("Reaction complete, heater stopped", "INFO")
        self.exp_log.record_step_end("粗产物制备", 4, True)
        return True

    def step5_cold_wash_1(self) -> bool:
        self.state = SynthesisState.COLD_WASH_1
        self.exp_log.record_step_start("冷水第一次洗涤", 5)
        try:
            self.transfer_liquid(Channel.COLD_WATER, Channel.FUNNEL, self.config.cold_wash1_water_vol, label="冷水加入砂芯漏斗")
            self.transfer_liquid(Channel.REACTOR, Channel.FUNNEL, self.config.cold_wash1_product_vol, label="反应产物加入砂芯漏斗")
            self.stirrer.start_overhead()
            self.transfer_liquid(Channel.FILTRATE, Channel.FUNNEL, self.config.cold_wash1_filtrate_vol, purge=False, label="滤液加入砂芯漏斗(一次取液)")
            self.wait_seconds(self.config.cold_wash1_wait_time, "冷水洗涤反应")
            self.transfer_liquid(Channel.FILTRATE, Channel.FUNNEL, self.config.cold_wash1_filtrate_vol, purge=True, label="滤液加入砂芯漏斗(二次取液)")
            self.vacuum.filter_for(self.config.vacuum_filter_time, "冷水一次洗涤抽滤")
            self._funnel_current_volume = 0.0
            self.exp_log.record_step_end("冷水第一次洗涤", 5, True)
            return True
        except Exception as e:
            logger.log(f"Cold wash 1 error: {e}", "CRIT")
            self.exp_log.record_error(RecoverableError(str(e), cause=e, step=5))
            self.exp_log.record_step_end("冷水第一次洗涤", 5, False)
            return False

    def step6_cold_wash_2(self) -> bool:
        self.state = SynthesisState.COLD_WASH_2
        self.exp_log.record_step_start("冷水第二次洗涤", 6)
        try:
            self.transfer_liquid(Channel.COLD_WATER, Channel.FUNNEL, self.config.cold_wash2_water_vol, label="冷水加入砂芯漏斗")
            self.vacuum.filter_for(self.config.vacuum_filter_time, "冷水二次洗涤抽滤")
            self.stirrer.stop_overhead()
            self.drain_funnel_to_waste(self.config.cold_wash2_drain_vol, "冷水洗涤滤液排废")
            self.exp_log.record_step_end("冷水第二次洗涤", 6, True)
            return True
        except Exception as e:
            logger.log(f"Cold wash 2 error: {e}", "CRIT")
            self.exp_log.record_error(RecoverableError(str(e), cause=e, step=6))
            self.exp_log.record_step_end("冷水第二次洗涤", 6, False)
            return False

    def step7_nahco3_dissolution(self) -> bool:
        self.state = SynthesisState.NAHCO3_DISSOLUTION
        self.exp_log.record_step_start("饱和碳酸氢钠溶解粗产物", 7)
        try:
            self.valve.switch_to(Channel.NAHCO3)
            self.pump.aspirate(self.config.nahco3_vol, self.config.pump_speed_slow, "NaHCO3吸液")
            self.valve.switch_to(Channel.FUNNEL)
            self.pump.pulse_dispense(self.config.nahco3_vol, self.config.nahco3_pulse_step,
                                     self.config.pump_speed_slow, delay=1.0, label="NaHCO3脉冲加入漏斗")
            self.pump.air_purge(label="NaHCO3管路排空")
            self._funnel_current_volume += self.config.nahco3_vol
            self.stirrer.start_overhead()
            self.transfer_liquid(Channel.FILTRATE, Channel.FUNNEL, self.config.nahco3_filtrate_vol, purge=False, label="滤液加入砂芯漏斗(一次取液)")
            self.wait_seconds(self.config.nahco3_wait_time, "NaHCO3溶解反应(除杂)")
            self.transfer_liquid(Channel.FILTRATE, Channel.FUNNEL, self.config.nahco3_filtrate_vol, purge=True, label="滤液加入砂芯漏斗(二次取液)")
            self.vacuum.filter_for(self.config.vacuum_filter_time, "NaHCO3洗涤抽滤")
            self.stirrer.stop_overhead()
            self.transfer_liquid(Channel.FILTRATE, Channel.REACTOR, self.config.nahco3_to_reactor_vol, label="滤液转入反应瓶")
            self._funnel_current_volume = 0.0
            self.exp_log.record_step_end("饱和碳酸氢钠溶解粗产物", 7, True)
            return True
        except Exception as e:
            logger.log(f"NaHCO3 dissolution error: {e}", "CRIT")
            self.exp_log.record_error(RecoverableError(str(e), cause=e, step=7))
            self.exp_log.record_step_end("饱和碳酸氢钠溶解粗产物", 7, False)
            return False

    def step8_ethanol_wash(self) -> bool:
        self.state = SynthesisState.ETHANOL_WASH
        self.exp_log.record_step_start("乙醇清洗砂芯漏斗", 8)
        try:
            self.transfer_liquid(Channel.ETHANOL, Channel.FUNNEL, self.config.ethanol_wash_vol, label="乙醇清洗砂芯漏斗")
            self.stirrer.start_overhead()
            self.wait_seconds(self.config.ethanol_wait_time, "乙醇清洗等待")
            self.vacuum.filter_for(self.config.vacuum_filter_time, "乙醇清洗抽滤")
            self.stirrer.stop_overhead()
            self.drain_funnel_to_waste(self.config.ethanol_drain_vol, "乙醇清洗滤液排废")
            self.clear_pipeline()
            self.transfer_liquid(Channel.REACTOR, Channel.FUNNEL, self.config.ethanol_product_vol, label="反应产物转入砂芯漏斗")
            self.clear_pipeline()
            self.exp_log.record_step_end("乙醇清洗砂芯漏斗", 8, True)
            return True
        except Exception as e:
            logger.log(f"Ethanol wash error: {e}", "CRIT")
            self.exp_log.record_error(RecoverableError(str(e), cause=e, step=8))
            self.exp_log.record_step_end("乙醇清洗砂芯漏斗", 8, False)
            return False

    def step9_hcl_precipitation(self) -> bool:
        self.state = SynthesisState.HCL_PRECIPITATION
        self.exp_log.record_step_start("盐酸酸化洗涤", 9)
        try:
            self.transfer_liquid(Channel.HCL, Channel.FUNNEL, self.config.hcl_vol_first, speed=self.config.pump_speed_slow, label="HCl加入砂芯漏斗(一次取液)")
            self.stirrer.start_overhead()
            self.wait_seconds(self.config.hcl_wait_time, "酸化反应等待")
            self.transfer_liquid(Channel.HCL, Channel.FUNNEL, self.config.hcl_vol_second, speed=self.config.pump_speed_drip, label="HCl加入砂芯漏斗(二次取液)")
            self.transfer_liquid(Channel.FILTRATE, Channel.FUNNEL, self.config.hcl_filtrate_vols[0], label="滤液转入砂芯漏斗(一次取液)")
            self.vacuum.filter_for(self.config.vacuum_filter_time, "酸化抽滤1")
            self.transfer_liquid(Channel.FILTRATE, Channel.FUNNEL, self.config.hcl_filtrate_vols[1], label="滤液转入砂芯漏斗(二次取液)")
            self.wait_seconds(self.config.hcl_wait_time, "酸化等待")
            self.vacuum.filter_for(self.config.vacuum_filter_time, "酸化抽滤2")
            self.transfer_liquid(Channel.FILTRATE, Channel.FUNNEL, self.config.hcl_filtrate_vols[2], label="滤液转入砂芯漏斗(三次取液)")
            self.wait_seconds(self.config.hcl_wait_time, "酸化等待")
            self.vacuum.filter_for(self.config.vacuum_filter_time, "酸化抽滤3")
            self.stirrer.stop_overhead()
            self.drain_funnel_to_waste(self.config.hcl_drain_vol, "酸化后滤液排废")
            self.clear_pipeline()
            self.exp_log.record_step_end("盐酸酸化洗涤", 9, True)
            return True
        except Exception as e:
            logger.log(f"HCl precipitation error: {e}", "CRIT")
            self.exp_log.record_error(RecoverableError(str(e), cause=e, step=9))
            self.exp_log.record_step_end("盐酸酸化洗涤", 9, False)
            return False

    def step10_final_wash(self) -> bool:
        self.state = SynthesisState.FINAL_WASH
        self.exp_log.record_step_start("冷水终洗", 10)
        try:
            self.transfer_liquid(Channel.COLD_WATER, Channel.FUNNEL, self.config.final_wash_vol, label="冷水终洗")
            self.vacuum.filter_for(self.config.vacuum_filter_time, "终洗抽滤")
            self._funnel_current_volume = 0.0
            self.exp_log.record_step_end("冷水终洗", 10, True)
            return True
        except Exception as e:
            logger.log(f"Final wash error: {e}", "CRIT")
            self.exp_log.record_step_end("冷水终洗", 10, False)
            return False

    def step11_precipitation(self) -> bool:
        self.state = SynthesisState.PRECIPITATION
        self.exp_log.record_step_start("沉淀优化(温度梯度结晶)", 11)
        try:
            for i, (start_t, end_t, duration_s) in enumerate(self.config.precipitation_temp_curve):
                logger.log(f"Gradient {i+1}: Cooling {start_t}℃ → {end_t}℃ over {duration_s}s", "INFO")
                self.stirrer.start_heating(start_t, 100)
                self.stirrer.wait_for_temperature(start_t, timeout=180)
                self.stirrer.stop_heating()
                self.stirrer.wait_for_cooldown(end_t, timeout=duration_s + 300)
                self.wait_seconds(duration_s // 3, f"梯度{i+1}恒温等待")
            self.exp_log.record_step_end("沉淀优化", 11, True)
            return True
        except Exception as e:
            logger.log(f"Precipitation error: {e}", "CRIT")
            self.exp_log.record_step_end("沉淀优化", 11, False)
            return False

    def step12_secondary_wash(self) -> bool:
        self.state = SynthesisState.SECONDARY_WASH
        self.exp_log.record_step_start("次级清洗", 12)
        try:
            for cycle in range(self.config.secondary_wash_cycles):
                logger.log(f"Secondary wash cycle {cycle+1}/{self.config.secondary_wash_cycles}", "INFO")
                self.transfer_liquid(Channel.COLD_WATER, Channel.FUNNEL, self.config.secondary_wash_volume, label=f"次级清洗水{cycle+1}")
                for pulse in range(self.config.backwash_pulses):
                    self.valve.switch_to(Channel.FILTRATE)
                    self.pump.aspirate(2.0, self.config.pump_speed_fast, f"反冲吸液{pulse+1}")
                    self.valve.switch_to(Channel.FUNNEL)
                    self.pump.dispense_all(self.config.pump_speed_fast, f"反冲排液{pulse+1}")
                self.vacuum.filter_for(self.config.vacuum_filter_time, f"次级清洗抽滤{cycle+1}")
                self._funnel_current_volume = 0.0
            self.exp_log.record_step_end("次级清洗", 12, True)
            return True
        except Exception as e:
            logger.log(f"Secondary wash error: {e}", "CRIT")
            self.exp_log.record_step_end("次级清洗", 12, False)
            return False

    def step13_harvest_predict(self) -> bool:
        self.state = SynthesisState.HARVEST_PREDICT
        self.exp_log.record_step_start("收割预测", 13)
        experiment_features = {
            "reaction_temp": self.config.reaction_temp,
            "reaction_time": self.config.reaction_time,
            "molar_ratio": self.config.calculate_molar_ratio(),
            "wash_cycles": self.config.secondary_wash_cycles,
            "nahco3_vol": self.config.nahco3_vol,
            "hcl_vol": self.config.hcl_vol_first + self.config.hcl_vol_second,
        }
        predicted_yield = self.ml_engine.predict_yield(experiment_features)
        if predicted_yield is not None:
            logger.log(f"ML Predicted Yield: {predicted_yield:.1f}%", "ML")
            self.exp_log.record_ml_feature("predicted_yield", predicted_yield, experiment_features)
        else:
            logger.log("Yield prediction model not ready, skipping prediction", "WARN")
        final_conversion = self.config.predict_conversion(self.config.reaction_temp, self.config.reaction_time)
        logger.log(f"Theoretical Conversion (Arrhenius): {final_conversion*100:.1f}%", "ML")
        self.exp_log.record_step_end("收割预测", 13, True)
        return True

    def step14_waste_audit(self) -> bool:
        self.state = SynthesisState.WASTE_AUDIT
        self.exp_log.record_step_start("废弃流审计与系统清理", 14)
        waste_stats = {
            "waste_transfers": sum(1 for t in self.exp_log.transfer_log if t.get("channel_dst") == Channel.WASTE.value),
            "total_waste_volume": sum(t.get("volume_mL", 0) for t in self.exp_log.transfer_log
                                      if t.get("channel_dst") == Channel.WASTE.value),
        }
        logger.log(f"Waste audit: {waste_stats}", "INFO")
        logger.log("Performing deep pipeline cleaning...", "INFO")
        cleaning_ports = [Channel.ETHANOL, Channel.FILTRATE, Channel.FUNNEL,
                          Channel.COLD_WATER, Channel.REACTOR, Channel.HCL, Channel.NAHCO3]
        for port in cleaning_ports:
            try:
                self.valve.switch_to(port)
                self.pump.air_purge(8.0, self.config.pump_speed_fast, label=f"Deep clean {port.display_name}")
            except Exception as e:
                logger.log(f"Deep clean port {port.value} failed: {e}", "WARN")
        self.valve.home()
        self.exp_log.record_step_end("废弃流审计与系统清理", 14, True)
        return True

    def step15_assessment(self) -> bool:
        self.state = SynthesisState.ASSESSMENT
        self.exp_log.record_step_start("系统评估与报告生成", 15)
        logger.log("Generating experiment report and plots...", "INFO")
        plot_path = self.exp_log.generate_plots()
        report_path = self.exp_log.generate_html_report()
        if plot_path:
            logger.log(f"Temperature/Conversion plots saved: {plot_path}", "INFO")
        if report_path:
            logger.log(f"HTML report saved: {report_path}", "INFO")
        self.exp_log.record_step_end("系统评估与报告生成", 15, True)
        return True

    def step16_human_gate(self) -> bool:
        self.state = SynthesisState.HUMAN_GATE
        self.exp_log.record_step_start("人机交互确认", 16)
        logger.log("Final extended vacuum filtration for product drying...", "INFO")
        self.vacuum.filter_extended(self.config.vacuum_filter_extended, "最终产物干燥抽滤")
        print("\n" + "="*55)
        print("  [手动操作] 请取下砂芯漏斗(端口2):")
        print("    1. 用药勺小心刮下白色阿司匹林晶体")
        print("    2. 收集于洁净表面皿中")
        print("    3. 置于烘箱 60℃ 烘干 30 分钟")
        print("    4. 待恢复室温后用分析天平称量质量")
        print("    5. 计算产率: (实际质量/理论质量) × 100%")
        print("    6. 可用熔点仪/红外光谱/液相色谱表征")
        print("="*55)
        actual_mass_g = None
        if self.config.interactive_mode:
            mass_input = input("[INPUT] 请输入产物质量 (单位g，保留3位小数): ")
            try:
                actual_mass_g = float(mass_input)
                yield_pct = self.config.calculate_yield(actual_mass_g)
                logger.log(f"Yield: {actual_mass_g:.3f}g / {self.config.theoretical_yield_g:.2f}g = {yield_pct:.1f}%", "INFO")
                self.exp_log.record_yield(actual_mass_g, yield_pct)
                experiment_features = {
                    "reaction_temp": self.config.reaction_temp,
                    "reaction_time": self.config.reaction_time,
                    "molar_ratio": self.config.calculate_molar_ratio(),
                    "wash_cycles": self.config.secondary_wash_cycles,
                    "nahco3_vol": self.config.nahco3_vol,
                    "hcl_vol": self.config.hcl_vol_first + self.config.hcl_vol_second,
                }
                self.ml_engine.update_yield_model(experiment_features, yield_pct)
            except ValueError:
                logger.log("Invalid mass input, skipping yield calculation", "WARN")
        self.exp_log.record_step_end("人机交互确认", 16, True)
        return True

    def step17_shutdown(self) -> bool:
        self.state = SynthesisState.SHUTDOWN
        self.exp_log.record_step_start("最终停机与数据回写", 17)
        logger.log("System shutting down...", "INFO")
        with suppress(Exception): self.stirrer.stop_heating()
        with suppress(Exception): self.stirrer.stop_overhead()
        with suppress(Exception): self.vacuum.stop()
        with suppress(Exception): self.valve.home()
        with suppress(Exception): self.pump.air_purge(5.0)
        with suppress(Exception): self.vision.release()
        with suppress(Exception): self.remote.stop()
        self.exp_log.save_snapshot({"state": self._state.name, "completed": True})
        self.exp_log.save()
        feature_stats = self.ml_engine.get_feature_statistics()
        logger.log(f"ML Feature Statistics: {json.dumps(feature_stats, indent=2, default=str)}", "ML")
        self.serial_mgr.disconnect()
        self.state = SynthesisState.COMPLETED
        logger.log("System safely shut down. Experiment COMPLETED.", "INFO")
        self.exp_log.record_step_end("最终停机与数据回写", 17, True)
        return True

    # ---- 紧急停止与暂停 ----
    def emergency_stop(self):
        if self._emergency_flag:
            return
        logger.log("!!! EMERGENCY STOP TRIGGERED !!!", "SAFE")
        self._emergency_flag = True
        self._pause_event.set()
        self.state = SynthesisState.EMERGENCY_STOP
        with suppress(Exception): self.stirrer.stop_heating()
        with suppress(Exception): self.stirrer.stop_overhead()
        with suppress(Exception): self.vacuum.stop()
        with suppress(Exception): self.valve.emergency_home()
        with suppress(Exception): self.pump.air_purge(5.0)
        self.exp_log.save_snapshot({
            "state": "EMERGENCY_STOP",
            "funnel_volume": self._funnel_current_volume,
            "timestamp": datetime.now().isoformat(),
        })
        self.exp_log.record_error(SafetyError("Emergency stop triggered"))
        logger.log("Emergency stop complete. All actuators halted.", "SAFE")

    def pause(self):
        if not self._pause_flag:
            self._pause_flag = True
            self._pause_event.clear()
            self.state = SynthesisState.PAUSED
            logger.log("Synthesis PAUSED", "INFO")

    def resume(self):
        if self._pause_flag:
            self._pause_flag = False
            self._pause_event.set()
            logger.log("Synthesis RESUMED", "INFO")

    # ---- 主执行流程 ----
    def run(self) -> bool:
        logger.log("Starting full synthesis workflow...", "INFO")
        steps = [
            ("Step 1: 系统自检",         self.step1_system_check),
            ("Step 2: 流体预处理",       self.step2_hydraulic_prep),
            ("Step 3: 环境校准",         self.step3_env_calibration),
            ("Step 4: 粗产物制备",       self.step4_crude_product),
            ("Step 5: 冷水一次洗涤",     self.step5_cold_wash_1),
            ("Step 6: 冷水二次洗涤",     self.step6_cold_wash_2),
            ("Step 7: NaHCO3溶解",      self.step7_nahco3_dissolution),
            ("Step 8: 乙醇清洗",         self.step8_ethanol_wash),
            ("Step 9: HCl酸化",          self.step9_hcl_precipitation),
            ("Step 10: 冷水终洗",        self.step10_final_wash),
            ("Step 11: 沉淀优化",        self.step11_precipitation),
            ("Step 12: 次级清洗",        self.step12_secondary_wash),
            ("Step 13: 收割预测",        self.step13_harvest_predict),
            ("Step 14: 废弃流审计",      self.step14_waste_audit),
            ("Step 15: 系统评估",        self.step15_assessment),
            ("Step 16: 产物收集",        self.step16_human_gate),
            ("Step 17: 最终停机",        self.step17_shutdown),
        ]
        for i, (step_name, step_func) in enumerate(steps):
            self.exp_log.record_audit("step_start", "system", {"step": step_name, "index": i})
            if self._emergency_flag:
                logger.log("Workflow aborted due to emergency stop!", "SAFE")
                self.step17_shutdown()
                return False
            self._current_step = i + 1
            logger.log(f"▶ Beginning {step_name}", "INFO")
            print(f"\n{'>'*60}")
            print(f">>> 开始执行: {step_name} ({i+1}/{len(steps)})")
            print(f"{'>'*60}")
            self.exp_log.save_snapshot({
                "current_step": self._current_step,
                "step_name": step_name,
                "state": self._state.name,
                "funnel_volume": self._funnel_current_volume,
            })
            try:
                success = step_func()
                if not success:
                    logger.log(f"{step_name} FAILED! Initiating shutdown...", "CRIT")
                    self.state = SynthesisState.ERROR
                    self.step17_shutdown()
                    return False
            except SafetyError as e:
                logger.log(f"SAFETY ERROR in {step_name}: {e}", "SAFE")
                self.emergency_stop()
                return False
            except CriticalError as e:
                logger.log(f"CRITICAL ERROR in {step_name}: {e}", "CRIT")
                self.state = SynthesisState.ERROR
                self.step17_shutdown()
                return False
            except Exception as e:
                logger.log(f"UNEXPECTED ERROR in {step_name}: {e}", "CRIT")
                logger.log(traceback.format_exc(), "DEBUG")
                self.state = SynthesisState.ERROR
                self.step17_shutdown()
                return False
        print("\n" + "="*60)
        print("  🎉 阿司匹林合成实验全部完成!")
        print("="*60)
        return True


# ============================================================
# 18. 命令行入口
# ============================================================
def main():
    import argparse
    parser = argparse.ArgumentParser(
        description="MLabs MAS 智能合成器 - 阿司匹林合成自动化控制 v11.0 (按图片端口重构版)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 经典模式 - 使用MAS_v11原始API（Dry-Run）
  python aspirin_v11.py --classic-mode --dry-run --speed 10

  # 高级模式 - 完整子系统（Dry-Run）
  python aspirin_v11.py --dry-run --speed 10

  # 实际合成运行（高级模式）
  python aspirin_v11.py --port COM3 --interactive

  # 实际合成运行（经典模式，使用MAS_v11）
  python aspirin_v11.py --classic-mode --port COM3 --interactive

  # 从配置文件加载
  python aspirin_v11.py --config config/my_experiment.json

  # 启用远程监控
  python aspirin_v11.py --dry-run --remote --ws-port 8765

  # 列出端口映射
  python aspirin_v11.py --list-ports
        """
    )
    parser.add_argument("--config", type=str, default=None, help="配置文件路径")
    parser.add_argument("--port", type=str, default="COM3", help="串口端口")
    parser.add_argument("--baud", type=int, default=9600, help="波特率")
    parser.add_argument("--dry-run", action="store_true", help="Dry-Run 模拟模式（无硬件）")
    parser.add_argument("--speed", type=float, default=10.0, help="Dry-Run 模拟速度倍率")
    parser.add_argument("--interactive", action="store_true", help="交互式模式（手动确认关键步骤）")
    parser.add_argument("--auto-confirm", action="store_true", help="自动确认所有步骤（无需人工干预）")
    parser.add_argument("--binary-protocol", action="store_true", help="使用二进制帧协议通讯")
    parser.add_argument("--remote", action="store_true", help="启用 WebSocket 远程监控")
    parser.add_argument("--ws-port", type=int, default=8765, help="WebSocket 端口")
    parser.add_argument("--save-config", type=str, default=None, help="保存当前配置到文件并退出")
    parser.add_argument("--save-template", action="store_true", help="导出默认配置模板(config_template.json)并退出")
    parser.add_argument("--validate", action="store_true", help="仅校验配置参数")
    parser.add_argument("--list-ports", action="store_true", help="列出端口映射表并退出")
    parser.add_argument("--test", action="store_true", help="测试模式（缩短等待时间，v2兼容）")
    parser.add_argument("--auto", action="store_true", help="自动确认（v2兼容别名）")
    parser.add_argument("--classic-mode", action="store_true", help="经典模式：使用MAS_v11原始API（简化部署）")
    parser.add_argument("--advanced-mode", action="store_true", help="高级模式：使用完整子系统（默认）")
    args = parser.parse_args()

    if args.config:
        try:
            config = SynthesisConfig.from_file(args.config)
            logger.log(f"Config loaded from {args.config}", "INFO")
        except Exception as e:
            logger.log(f"Failed to load config: {e}", "CRIT")
            sys.exit(1)
    else:
        config = SynthesisConfig()

    config.serial_port = args.port
    config.baud_rate = args.baud
    config.dry_run = args.dry_run
    config.dry_run_simulation_speed = args.speed
    config.interactive_mode = args.interactive
    config.auto_confirm = args.auto_confirm or args.auto
    config.use_binary_protocol = args.binary_protocol
    config.enable_remote_monitor = args.remote
    config.remote_monitor_port = args.ws_port
    config.test_mode = args.test
    if args.classic_mode:
        config.use_mas_v11_api = True
    if args.advanced_mode:
        config.use_mas_v11_api = False

    if args.save_config:
        config.save_to_file(args.save_config)
        logger.log(f"Config saved to {args.save_config}", "INFO")
        sys.exit(0)
    if args.save_template:
        template_path = "config_template.json"
        config.save_to_file(template_path)
        logger.log(f"Config template saved to {template_path}", "INFO")
        sys.exit(0)
    if args.list_ports:
        print("\n端口映射表（8联阀）：")
        print("-" * 40)
        for ch in Channel:
            profile = PORT_MAP.get(ch.value)
            compat = ", ".join(profile.chemical_compatibility) if profile else "N/A"
            print(f"  {ch.value}: {ch.display_name:8s} | 材质:{profile.material if profile else 'N/A':4s} | 兼容:{compat}")
        print("-" * 40)
        sys.exit(0)

    warnings = config.validate()
    if warnings:
        logger.log("Configuration warnings:", "WARN")
        for w in warnings:
            logger.log(f"  ⚠ {w}", "WARN")
        if args.validate:
            sys.exit(1)
    if args.validate:
        logger.log("Configuration is valid ✓", "INFO")
        sys.exit(0)

    logger.log("=" * 60, "INFO")
    logger.log("  MLabs MAS Aspirin Synthesizer v11.0 (按图片端口重构版)", "INFO")
    logger.log(f"  Mode: {'Classic (MAS_v11 API)' if config.use_mas_v11_api else 'Advanced (v11 Protocol)'}", "INFO")
    logger.log(f"  Dry-Run: {config.dry_run} | Speed: {config.dry_run_simulation_speed}x", "INFO")
    logger.log(f"  Port: {config.serial_port} | Baud: {config.baud_rate}", "INFO")
    logger.log(f"  Molar Ratio: {config.calculate_molar_ratio():.3f}", "INFO")
    logger.log("=" * 60, "INFO")
    logger.dry_run_mode = config.dry_run

    synthesizer = Synthesizer(config)
    success = synthesizer.run()
    if success:
        logger.log("🎉 Aspirin synthesis completed successfully!", "INFO")
        sys.exit(0)
    else:
        logger.log("❌ Aspirin synthesis failed!", "CRIT")
        sys.exit(1)


if __name__ == "__main__":
    main()
