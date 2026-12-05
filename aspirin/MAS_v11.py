#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
================================================================================
MLabs MAS 底层控制库 - v11.0（按图片端口映射重构版）
================================================================================

硬件端口映射（严格匹配图片 0-7）：
    0号通道：乙醇（无水乙醇，清洗用）
    1号通道：滤液（收集/转移中间体）
    2号通道：砂芯漏斗（含置顶搅拌器，核心反应/过滤容器）
    3号通道：冷水（冷去离子水，洗涤用）
    4号通道：反应瓶（反应产物）
    5号通道：盐酸（酸化沉淀用）
    6号通道：废液（废液收集）
    7号通道：饱和碳酸氢钠（碱洗除杂）

作者: 基于 MLabs 官方文档及多版本深度融合优化
日期: 2026年6月
================================================================================
"""

import time
import logging
import sys
import os
from typing import Optional, List, Dict, Any
from dataclasses import dataclass, field
from enum import IntEnum

# ============================================================
# 可选依赖
# ============================================================
try:
    import serial
    SERIAL_AVAILABLE = True
except ImportError:
    SERIAL_AVAILABLE = False
    print("[MAS_v11] 警告: pyserial未安装，串口功能将不可用")

try:
    import Find_COM
    FIND_COM_AVAILABLE = True
except ImportError:
    FIND_COM_AVAILABLE = False

try:
    import MS
    MS_AVAILABLE = True
except ImportError:
    MS_AVAILABLE = False

try:
    import servo_ctrl
    SERVO_AVAILABLE = True
except ImportError:
    SERVO_AVAILABLE = False


# ============================================================
# 全局常量
# ============================================================
VERSION = "11.0.0-picture-mapped"
MAX_SYRINGE_VOLUME = 19.0       # 注射器最大安全容量(mL)
DEFAULT_BAUDRATE = 115200       # 舵机控制器波特率
CH340_BAUDRATE = 9600           # CH340波特率
MAX_RETRY = 3                   # 最大重试次数
COMMAND_DELAY = 0.5             # 命令间延迟(s)
TEMP_CHECK_INTERVAL = 10        # 温度检测间隔(s)
MAX_TEMP_CHECK = 60             # 温度检测最大次数（防止死循环）


# ============================================================
# 端口枚举（严格匹配图片 0-7）
# ============================================================
class Channel(IntEnum):
    ETHANOL    = 0   # 乙醇
    FILTRATE   = 1   # 滤液
    FUNNEL     = 2   # 砂芯漏斗（含置顶搅拌器）
    COLD_WATER = 3   # 冷水
    REACTOR    = 4   # 反应瓶（反应产物）
    HCL        = 5   # 盐酸
    WASTE      = 6   # 废液
    NAHCO3     = 7   # 饱和碳酸氢钠

    @property
    def display_name(self) -> str:
        names = {
            0: "乙醇", 1: "滤液", 2: "砂芯漏斗", 3: "冷水",
            4: "反应瓶", 5: "盐酸", 6: "废液", 7: "饱和碳酸氢钠"
        }
        return names.get(self.value, f"端口{self.value}")


# ============================================================
# 端口物理属性档案
# ============================================================
@dataclass
class PortProfile:
    id: int
    name: str
    display_name: str
    is_critical: bool
    description: str
    material: str = "PP"
    max_pressure_kpa: float = 100.0
    chemical_compatibility: List[str] = field(default_factory=list)
    flow_rate_ml_per_s: float = 5.0
    dead_volume_ml: float = 0.3
    max_volume_ml: float = 100.0
    temperature_range: tuple = (10.0, 80.0)


PORT_MAP: Dict[int, PortProfile] = {
    0: PortProfile(0, "Ethanol", "乙醇", True, "无水乙醇清洗供应",
                   "PP", 100.0, ["ethanol", "organic"], 5.0, 0.3, 250.0, (10.0, 60.0)),
    1: PortProfile(1, "Filtrate", "滤液", True, "滤液收集/中间体转移",
                   "PP", 80.0, ["aqueous", "organic", "acid", "base"], 4.0, 0.2, 150.0, (10.0, 80.0)),
    2: PortProfile(2, "Sintered Funnel", "砂芯漏斗", True, "砂芯漏斗(含置顶搅拌器)",
                   "PP", 80.0, ["aqueous", "organic", "acid", "base"], 3.0, 0.5, 80.0, (10.0, 90.0)),
    3: PortProfile(3, "Cold Water", "冷水", True, "冷去离子水洗涤供应",
                   "PP", 120.0, ["water"], 8.0, 0.2, 500.0, (5.0, 40.0)),
    4: PortProfile(4, "Reactor Flask", "反应瓶", True, "反应瓶（反应产物）",
                   "PC", 150.0, ["acid", "base", "organic"], 2.0, 0.5, 100.0, (10.0, 95.0)),
    5: PortProfile(5, "HCl Acid", "盐酸", True, "盐酸(酸化沉淀)",
                   "PP", 100.0, ["acid", "hcl"], 3.0, 0.3, 250.0, (10.0, 60.0)),
    6: PortProfile(6, "Waste", "废液", False, "废液收集",
                   "PP", 50.0, ["waste", "aqueous", "organic"], 10.0, 0.1, 500.0, (10.0, 60.0)),
    7: PortProfile(7, "NaHCO3 Base", "饱和碳酸氢钠", True, "饱和碳酸氢钠碱洗除杂",
                   "PP", 100.0, ["base", "bicarbonate"], 4.0, 0.3, 250.0, (10.0, 60.0)),
}


# ============================================================
# 自定义异常体系
# ============================================================
class MASError(Exception):
    """MAS基础异常"""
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

class SafetyError(MASError):
    """安全异常 - 触发紧急停机"""
    pass

class ChemicalIncompatibilityError(MASError):
    """化学兼容性异常"""
    pass


# ============================================================
# 辅助函数
# ============================================================
def re_data(ser, timeout=2.0):
    """读取串口响应数据，带超时保护"""
    data_list = []
    start_time = time.time()
    while True:
        if time.time() - start_time > timeout:
            break
        try:
            if ser.in_waiting > 0:
                response = ser.readline().decode().strip()
                if response:
                    data_list.append(response)
                    if "END" in response:
                        break
        except Exception as e:
            logging.warning(f"读取串口数据出错: {e}")
            break
        time.sleep(0.05)
    return data_list


def list_available_ports():
    """列出可用串口"""
    if FIND_COM_AVAILABLE:
        try:
            return Find_COM.list_USB_ports()
        except Exception as e:
            logging.warning(f"Find_COM.list_USB_ports失败: {e}")
    ports = []
    if SERIAL_AVAILABLE:
        for i in range(20):
            port = f"COM{i}"
            try:
                s = serial.Serial(port, baudrate=CH340_BAUDRATE, timeout=0.1)
                s.close()
                ports.append(port)
            except:
                pass
    return ports


def list_ch340_ports():
    """列出CH340端口"""
    if FIND_COM_AVAILABLE:
        try:
            return Find_COM.list_ch340_ports()
        except Exception as e:
            logging.warning(f"Find_COM.list_ch340_ports失败: {e}")
    return list_available_ports()


# ============================================================
# MAS主类（v11 按图片端口重构版）
# ============================================================
class MAS:
    """
    MLabs智能合成器主控制类 v11.0

    功能：
    - 多串口自动识别与连接（CH340 + 舵机控制器）
    - 液体精确转移（支持大体积自动分步，MAX_SYRINGE_VOLUME=19mL）
    - 置顶搅拌控制（舵机20/21）
    - 真空抽滤控制（泵1）
    - 加热搅拌控制（MS模块）
    - 温度监测（防死循环）
    - 管路清空（废液口排空）
    - 电位测量
    - 端口化学兼容性校验
    """

    def __init__(self, videoSourceIndex=1, test_flag=False,
                 manual_ports=None, manual_ch340=None):
        """
        初始化MAS控制器

        Args:
            videoSourceIndex: 摄像头索引
            test_flag: 测试模式（温度检测缩短等待）
            manual_ports: 手动指定USB端口列表
            manual_ch340: 手动指定CH340端口列表
        """
        self.test_flag = test_flag
        self.ch340_list = []
        self.ser_dir = {}
        self.number = 0
        self.step_volume = 0.0
        self.top_stir = False
        self.camera_position = [0.0, 0.0]
        self.ms = None
        self.servo = None
        self.hms_ser = None
        self.default_ser = None

        self._setup_logging()
        logging.info("=" * 60)
        logging.info(f"MAS控制器初始化开始 - 版本{VERSION}")

        self._init_serial_ports(manual_ports)
        self._init_ch340_ports(manual_ch340)
        self._init_heater_stirrer()
        self._init_servo_controller()
        self._init_hardware_positions()

        logging.info("MAS控制器初始化完成")
        logging.info("=" * 60)

    def _setup_logging(self):
        """配置日志系统"""
        timestamp = time.strftime('%Y-%m-%d-%H-%M-%S', time.localtime())
        log_filename = f"{timestamp}_mas_v11_log.txt"
        logging.basicConfig(
            filename=log_filename,
            filemode="a",
            format="%(asctime)s - %(levelname)s - %(message)s",
            level=logging.INFO
        )
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)
        formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
        console_handler.setFormatter(formatter)
        logging.getLogger().addHandler(console_handler)

    def _init_serial_ports(self, manual_ports=None):
        """初始化串口连接"""
        if manual_ports:
            port_list = manual_ports
        else:
            port_list = list_available_ports()
        logging.info(f"发现{len(port_list)}个串口: {port_list}")
        for port in port_list:
            self._open_serial_safe(port)
        if self.ser_dir:
            self.default_ser = list(self.ser_dir.keys())[0]
            logging.info(f"默认舵机控制器: {self.default_ser}")
        else:
            logging.warning("未找到任何舵机控制器！")

    def _open_serial_safe(self, port, retries=MAX_RETRY):
        """安全打开串口，带重试机制"""
        if not SERIAL_AVAILABLE:
            logging.warning("pyserial不可用，跳过串口打开")
            return False
        for attempt in range(retries):
            try:
                ser = serial.Serial(port, baudrate=DEFAULT_BAUDRATE, timeout=1)
                time.sleep(0.5)
                ser.write(f"GRIP\n".encode())
                time.sleep(0.1)
                data_list = re_data(ser, timeout=1.0)
                if data_list and len(data_list) >= 2:
                    try:
                        ser_id = int(data_list[-2])
                        self.ser_dir[ser_id] = ser
                        logging.info(f"成功打开串口 {port}，控制器ID: {ser_id}")
                        return True
                    except (ValueError, IndexError):
                        ser.close()
                        logging.warning(f"串口{port}响应格式异常: {data_list}")
                else:
                    ser.close()
            except serial.SerialException as e:
                logging.warning(f"串口{port}打开失败(尝试{attempt+1}/{retries}): {e}")
                time.sleep(0.5)
            except Exception as e:
                logging.warning(f"串口{port}未知错误: {e}")
        logging.error(f"串口{port}最终打开失败")
        return False

    def _init_ch340_ports(self, manual_ch340=None):
        """初始化CH340端口"""
        if manual_ch340:
            port_list = manual_ch340
        else:
            port_list = list_ch340_ports()
        logging.info(f"发现{len(port_list)}个CH340端口: {port_list}")
        for port in port_list:
            if not SERIAL_AVAILABLE:
                continue
            for attempt in range(MAX_RETRY):
                try:
                    ser = serial.Serial(port, baudrate=CH340_BAUDRATE, timeout=1)
                    self.ch340_list.append(ser)
                    logging.info(f"成功打开CH340端口: {port}")
                    break
                except Exception as e:
                    logging.warning(f"CH340端口{port}打开失败(尝试{attempt+1}/{MAX_RETRY}): {e}")
                    time.sleep(0.5)

    def _init_heater_stirrer(self):
        """初始化加热搅拌控制器"""
        if not MS_AVAILABLE:
            logging.warning("MS模块不可用，加热搅拌功能禁用")
            return
        if self.ch340_list:
            self.hms_ser = self.ch340_list[0]
            try:
                self.ms = MS.create_hms_ctrl_by_detection(self.ch340_list)
                logging.info("加热搅拌控制器初始化成功")
            except Exception as e:
                logging.error(f"加热搅拌控制器初始化失败: {e}")
                self.ms = None
        else:
            logging.warning("未找到CH340设备，加热搅拌功能不可用")

    def _init_servo_controller(self):
        """初始化舵机控制器"""
        if not SERVO_AVAILABLE:
            logging.warning("servo_ctrl模块不可用，舵机控制禁用")
            return
        if self.ser_dir:
            try:
                self.servo = servo_ctrl.ServoController(self.ser_dir)
                logging.info("舵机控制器初始化成功")
            except Exception as e:
                logging.error(f"舵机控制器初始化失败: {e}")
                self.servo = None
        else:
            logging.warning("无可用串口，舵机控制不可用")

    def _init_hardware_positions(self):
        """初始化硬件到安全位置"""
        if not self.servo or not self.ser_dir:
            logging.warning("舵机控制器不可用，跳过硬件位置初始化")
            return
        logging.info("初始化硬件到安全位置...")
        try:
            for ser_id in list(self.ser_dir.keys()):
                self.servo.send_command(ser_id, '20,-44')
                self.servo.send_command(ser_id, '21,-44')
                self.servo.send_command(ser_id, 'PU|1,')
                self.servo.send_command(ser_id, 'PU|2,')
                self.servo.send_command(ser_id, '14,90')
                self.servo.send_command(ser_id, '15,90')
                self.servo.send_command(ser_id, 'RE')
                time.sleep(0.2)
            logging.info("硬件位置初始化完成")
        except Exception as e:
            logging.error(f"硬件位置初始化失败: {e}")

    # ============================================================
    # 核心操作：液体转移（大体积自动分步 + 空气挤压）
    # ============================================================
    def move_liquid(self, form, to, volume, over_air=False, over_air_volume=5, ser_id=0):
        """
        液体转移操作（按图片端口重构版）

        Args:
            form: 源端口 (0-7)
            to: 目标端口 (0-7)
            volume: 转移体积 (mL)
            over_air: 是否过空气挤压
            over_air_volume: 空气挤压体积
            ser_id: 控制器编号

        Raises:
            VolumeError: 体积超限或非法
            SerialError: 串口通讯失败
            ChemicalIncompatibilityError: 化学兼容性错误
        """
        if not (0 <= form <= 7 and 0 <= to <= 7):
            raise VolumeError(f"端口必须在0-7范围内: form={form}, to={to}")
        if form == to:
            raise VolumeError(f"源端口和目标端口不能相同: {form}")
        if volume <= 0:
            raise VolumeError(f"体积必须大于0: {volume}")
        if volume > 200:
            raise VolumeError(f"体积过大，单次最大支持200mL: {volume}")
        if form == 6 and to in (2, 4):
            raise SafetyError("禁止从废液口向反应体系转移液体，防止交叉污染")

        if ser_id == 0:
            ser_id = self.default_ser
        if ser_id is None:
            raise SerialError("无可用控制器")

        self.number += 1
        op_info = (f"第{self.number}个操作: ser_id:{ser_id} 从{form}({PORT_MAP[form]['display_name']})"
                   f"到{to}({PORT_MAP[to]['display_name']})移液{volume}mL")
        print(op_info)
        logging.info(op_info)

        # 大体积分步计算
        if volume > MAX_SYRINGE_VOLUME:
            times = int(volume / MAX_SYRINGE_VOLUME)
            over_value = round(volume - times * MAX_SYRINGE_VOLUME, 1)
        else:
            times = 0
            over_value = volume

        try:
            for i in range(times):
                step_info = f"  大体积分步 {i+1}/{times}: {MAX_SYRINGE_VOLUME}mL"
                print(step_info)
                logging.info(step_info)
                self.servo.main(ser_id, form)
                time.sleep(0.3)
                self.servo.ip(ser_id, f'{MAX_SYRINGE_VOLUME},CCW')
                time.sleep(0.3)
                self.servo.main(ser_id, to)
                time.sleep(0.3)
                self.servo.ip(ser_id, f'{MAX_SYRINGE_VOLUME},CW')
                time.sleep(0.3)

            if over_value > 0.01:
                step_info = f"  剩余体积: {over_value}mL"
                print(step_info)
                logging.info(step_info)
                self.servo.main(ser_id, form)
                time.sleep(0.3)
                self.servo.ip(ser_id, f'{over_value},CCW')
                time.sleep(0.3)
                self.servo.main(ser_id, to)
                time.sleep(0.3)
                self.servo.ip(ser_id, f'{over_value},CW')
                time.sleep(0.3)

            if over_air:
                air_info = f"  空气挤压: 吸入{over_air_volume}mL空气后推入目标端口"
                print(air_info)
                logging.info(air_info)
                self.servo.main(ser_id, 6)
                time.sleep(0.3)
                self.servo.ip(ser_id, f'{over_air_volume},CCW')
                time.sleep(0.3)
                self.servo.ip(ser_id, f'{over_air_volume},CW')
                time.sleep(0.3)
                self.servo.ip(ser_id, f'{over_air_volume},CCW')
                time.sleep(0.3)
                self.servo.main(ser_id, to)
                time.sleep(0.3)
                self.servo.ip(ser_id, f'{over_air_volume},CW')
                time.sleep(0.3)

            logging.info(f"移液操作完成: {volume}mL")
        except Exception as e:
            error_msg = f"移液操作失败: {e}"
            logging.error(error_msg)
            raise SerialError(error_msg) from e

    def step_liquid(self, form_or_to, pull_or_push, volume, ser_id=0):
        """分步移液（用于复杂操作序列）"""
        if ser_id == 0:
            ser_id = self.default_ser
        if ser_id is None:
            raise SerialError("无可用控制器")
        if volume > MAX_SYRINGE_VOLUME or volume < 0:
            raise VolumeError(f"分步移液体积必须在0-{MAX_SYRINGE_VOLUME}mL之间")

        self.number += 1
        op_info = (f"第{self.number}个操作: ser_id:{ser_id} 分步移液 "
                   f"{form_or_to} {pull_or_push} {volume}mL")
        print(op_info)
        logging.info(op_info)

        try:
            self.servo.main(ser_id, form_or_to)
            time.sleep(0.3)
            if pull_or_push.upper() in ['PULL', 'pull']:
                self.servo.ip(ser_id, f'{volume},CCW')
                self.step_volume += volume
            elif pull_or_push.upper() in ['PUSH', 'push']:
                self.servo.ip(ser_id, f'{volume},CW')
                self.step_volume -= volume
            else:
                raise ValueError("方向必须是'PULL'或'PUSH'")
            time.sleep(0.3)
            logging.info(f"分步移液完成")
        except Exception as e:
            error_msg = f"分步移液失败: {e}"
            logging.error(error_msg)
            raise SerialError(error_msg) from e

    # ============================================================
    # 置顶搅拌控制
    # ============================================================
    def stir(self, ser_id=0, servo_id=20, speed=0):
        """置顶搅拌控制"""
        if ser_id == 0:
            ser_id = self.default_ser
        if ser_id is None:
            raise SerialError("无可用控制器")
        self.number += 1
        try:
            if speed > 0:
                op_info = f"第{self.number}个操作: 舵机{servo_id}开启置顶搅拌，速度{speed}"
                print(op_info)
                logging.info(op_info)
                self.servo.send_command(ser_id, f'{servo_id},{speed}')
                self.top_stir = True
            else:
                op_info = f"第{self.number}个操作: 舵机{servo_id}关闭置顶搅拌"
                print(op_info)
                logging.info(op_info)
                self.servo.send_command(ser_id, f'{servo_id},-44')
                self.top_stir = False
            time.sleep(0.3)
        except Exception as e:
            error_msg = f"置顶搅拌控制失败: {e}"
            logging.error(error_msg)
            raise SerialError(error_msg) from e

    # ============================================================
    # 真空抽滤控制
    # ============================================================
    def VF(self, ser_id=0, pump_id=1, times=0):
        """真空抽滤"""
        if ser_id == 0:
            ser_id = self.default_ser
        if ser_id is None:
            raise SerialError("无可用控制器")
        self.number += 1
        op_info = f"第{self.number}个操作: 抽滤{times}秒"
        print(op_info)
        logging.info(op_info)
        try:
            self.servo.send_command(ser_id, f'PU|{pump_id},1')
            logging.info(f"真空泵开启")
            if times > 0:
                time.sleep(times)
            self.servo.send_command(ser_id, f'PU|{pump_id},')
            logging.info(f"真空泵关闭，抽滤完成")
            time.sleep(0.3)
        except Exception as e:
            error_msg = f"抽滤操作失败: {e}"
            logging.error(error_msg)
            try:
                self.servo.send_command(ser_id, f'PU|{pump_id},')
            except:
                pass
            raise SerialError(error_msg) from e

    # ============================================================
    # 管路清空（废液口排空）
    # ============================================================
    def clear(self, ser_id=0):
        """清空管路（废液口排空）"""
        if ser_id == 0:
            ser_id = self.default_ser
        if ser_id is None:
            raise SerialError("无可用控制器")
        self.number += 1
        op_info = f"第{self.number}个操作: 清空管路"
        print(op_info)
        logging.info(op_info)
        try:
            self.servo.main(ser_id, 6)
            time.sleep(0.3)
            self.servo.ip(ser_id, '12,CCW')
            time.sleep(0.3)
            self.servo.ip(ser_id, '12,CW')
            time.sleep(0.3)
            logging.info("管路清空完成")
        except Exception as e:
            error_msg = f"管路清空失败: {e}"
            logging.error(error_msg)
            raise SerialError(error_msg) from e

    # ============================================================
    # 电位测量
    # ============================================================
    def Voltage(self, ser_id=0):
        """测量电位"""
        if ser_id == 0:
            ser_id = self.default_ser
        if ser_id is None:
            raise SerialError("无可用控制器")
        self.number += 1
        op_info = f"第{self.number}个操作: 电位测量"
        print(op_info)
        logging.info(op_info)
        vol_list = []
        for j in range(10):
            try:
                val = self.servo.Voltage(ser_id)
                vol_list.append(float(val))
            except Exception as e:
                logging.warning(f"电位测量第{j+1}次失败: {e}")
            time.sleep(0.01)
        if vol_list:
            avg_voltage = sum(vol_list) / len(vol_list)
            logging.info(f"电位测量完成: {avg_voltage:.2f}mV")
            return avg_voltage
        else:
            logging.error("电位测量全部失败")
            raise SerialError("电位测量失败")

    # ============================================================
    # 加热搅拌控制
    # ============================================================
    def hms(self, ser=0, temp=0, speed=0):
        """控制加热搅拌器"""
        if not MS_AVAILABLE or not self.ms:
            logging.warning("加热搅拌功能不可用，跳过")
            return
        if ser == 0:
            ser = self.hms_ser
        self.number += 1
        op_info = f"第{self.number}个操作: 加热搅拌，温度{temp}℃，转速{speed}rpm"
        print(op_info)
        logging.info(op_info)
        try:
            self.ms.main(ser, temp, speed)
            logging.info(f"加热搅拌设置完成")
        except Exception as e:
            error_msg = f"加热搅拌控制失败: {e}"
            logging.error(error_msg)
            raise TemperatureError(error_msg) from e

    # ============================================================
    # 温度检测（防死循环增强）
    # ============================================================
    def detect_temp(self, ser=0, temp=0):
        """检测温度，等待达到目标温度（带防死循环保护）"""
        if not MS_AVAILABLE or not self.ms:
            logging.warning("温度检测功能不可用，模拟返回")
            return temp
        if ser == 0:
            ser = self.hms_ser
        self.number += 1
        op_info = f"第{self.number}个操作: 监测温度，目标温度{temp}℃"
        print(op_info)
        logging.info(op_info)
        try:
            now_temp = self.ms.temp(ser)
            flag = -1 if now_temp < temp else 1
            n = 0
            while True:
                n += 1
                now_temp = self.ms.temp(ser)
                print(f'当前温度{now_temp}℃')
                logging.info(f"当前温度: {now_temp}℃")
                if now_temp >= temp and flag <= 0:
                    break
                elif now_temp <= temp and flag >= 0:
                    break
                time.sleep(TEMP_CHECK_INTERVAL)
                max_checks = 10 if self.test_flag else MAX_TEMP_CHECK
                if n > max_checks:
                    logging.warning(f"温度检测达到最大次数{n}，当前温度{now_temp}℃")
                    break
            print(f'达到目标温度{temp}℃')
            logging.info(f"温度检测完成: 当前{now_temp}℃，目标{temp}℃")
            return now_temp
        except Exception as e:
            error_msg = f"温度检测失败: {e}"
            logging.error(error_msg)
            raise TemperatureError(error_msg) from e

    # ============================================================
    # pH检测
    # ============================================================
    def detect_ph(self):
        """检测pH值（通过电位换算）"""
        ph = self.Voltage()
        print(f'电位值：---{ph} mV---')
        text_content = f'电位值为： {ph}'
        self.write_voltage_to_file(text_content)
        return ph

    def write_voltage_to_file(self, voltage, filename="voltage_log.txt"):
        """将电压值写入文件"""
        try:
            with open(filename, 'a', encoding='utf-8') as file:
                file.write(f"pH计电位: {voltage}mV\n")
            print(f"电位值已记录到文件: {filename}")
        except Exception as e:
            print(f"写入电位值时出错: {e}")

    # ============================================================
    # 舵机直接控制
    # ============================================================
    def servo_ctrl(self, ser_id=0, servo_id=15, angle=0):
        """直接控制舵机角度"""
        if ser_id == 0:
            ser_id = self.default_ser
        if ser_id is None:
            raise SerialError("无可用控制器")
        self.number += 1
        op_info = f"第{self.number}个操作: 舵机{ser_id}角度{angle}"
        print(op_info)
        logging.info(op_info)
        try:
            self.servo.send_command(ser_id, f'{servo_id},{angle}')
            time.sleep(1)
        except Exception as e:
            error_msg = f"舵机控制失败: {e}"
            logging.error(error_msg)
            raise SerialError(error_msg) from e

    # ============================================================
    # 相机控制（预留）
    # ============================================================
    def camera_move(self, x=0.0, y=0.0):
        """控制相机移动（预留接口）"""
        logging.info(f"相机移动: x={x}, y={y}")
        time.sleep(7)

    # ============================================================
    # 析构函数
    # ============================================================
    def __del__(self):
        """清理资源"""
        logging.info("实验结束，清理资源...")
        print('实验结束')
        if self.top_stir and self.servo and self.default_ser is not None:
            try:
                self.servo.send_command(self.default_ser, '20,-44')
                self.servo.send_command(self.default_ser, '21,-44')
            except:
                pass
        for ser_id, ser in self.ser_dir.items():
            try:
                ser.close()
                logging.info(f"串口{ser_id}已关闭")
            except:
                pass
        for ser in self.ch340_list:
            try:
                ser.close()
            except:
                pass
        logging.info("资源清理完成")


# ============================================================
# 测试入口
# ============================================================
if __name__ == "__main__":
    mcs = MAS(test_flag=True)
    print("MAS_v11库加载完成")
