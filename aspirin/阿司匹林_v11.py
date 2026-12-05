#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
================================================================================
阿司匹林合成自动化程序 - 轻量简洁版 v11.0（按图片端口映射重构版）
================================================================================

端口映射（严格匹配图片 0-7）：
    0: 乙醇      1: 滤液      2: 砂芯漏斗   3: 冷水
    4: 反应瓶    5: 盐酸      6: 废液      7: 饱和碳酸氢钠

实验流程（7大步骤，简洁版）：
    Step 1: 粗产物制备（手动加料 + 80℃/200rpm/15min）
    Step 2: 冷水第一次洗涤
    Step 3: 冷水第二次洗涤
    Step 4: 饱和碳酸氢钠溶解粗产物
    Step 5: 乙醇清洗砂芯漏斗
    Step 6: 盐酸酸化洗涤粗产物
    Step 7: 产物收集与表征

作者: 基于 MLabs 官方文档及多版本深度融合优化
日期: 2026年6月
================================================================================
"""

import sys
import os
import time
import logging

# 添加当前目录到路径，确保能导入MAS_v11
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import MAS_v11 as MAS
    MAS_AVAILABLE = True
except ImportError as e:
    MAS_AVAILABLE = False
    print(f"警告: 无法导入MAS_v11模块: {e}")
    print("将使用模拟模式运行")
    class MockMAS:
        def __init__(self, *args, **kwargs):
            print("[模拟模式] MAS控制器初始化")
            self.ch340_list = [None]
            self.servo = None
            self.default_ser = None
        def move_liquid(self, *args, **kwargs):
            print(f"[模拟] 移液: {args}, {kwargs}")
        def stir(self, *args, **kwargs):
            print(f"[模拟] 搅拌: {args}, {kwargs}")
        def VF(self, *args, **kwargs):
            print(f"[模拟] 抽滤: {args}, {kwargs}")
        def clear(self, *args, **kwargs):
            print(f"[模拟] 清空管路")
        def hms(self, *args, **kwargs):
            print(f"[模拟] 加热搅拌: {args}, {kwargs}")
        def detect_temp(self, *args, **kwargs):
            print(f"[模拟] 温度检测")
            return 80.0
    MAS = MockMAS


# ============================================================
# 通道枚举（严格匹配图片 0-7）
# ============================================================
class Channel:
    ETHANOL    = 0
    FILTRATE   = 1
    FUNNEL     = 2
    COLD_WATER = 3
    REACTOR    = 4
    HCL        = 5
    WASTE      = 6
    NAHCO3     = 7

    NAMES = {
        0: "乙醇", 1: "滤液", 2: "砂芯漏斗", 3: "冷水",
        4: "反应瓶", 5: "盐酸", 6: "废液", 7: "饱和碳酸氢钠"
    }


# ============================================================
# 实验配置（严格匹配图片端口）
# ============================================================
class ExperimentConfig:
    """实验参数配置 - 简洁版"""

    # 反应条件
    REACTION_TEMP = 80          # 反应温度 ℃
    REACTION_RPM = 200          # 搅拌转速
    REACTION_TIME = 900         # 反应时间 s (15min)

    # 体积参数（严格匹配PDF）
    COLD_WASH1_WATER = 40       # 冷水第一次洗涤-冷水体积
    COLD_WASH1_PRODUCT = 20     # 冷水第一次洗涤-产物体积
    COLD_WASH1_FILTRATE = 36    # 冷水第一次洗涤-滤液体积（每次）
    COLD_WASH1_WAIT = 100       # 冷水第一次洗涤-等待时间

    COLD_WASH2_WATER = 10       # 冷水第二次洗涤-冷水体积
    COLD_WASH2_DRAIN = 60       # 冷水第二次洗涤-排废体积

    NAHCO3_VOLUME = 24          # 饱和碳酸氢钠体积
    NAHCO3_FILTRATE = 20        # NaHCO3步骤滤液体积（每次）
    NAHCO3_WAIT = 100           # NaHCO3步骤等待时间
    NAHCO3_TO_REACTOR = 40      # 滤液转反应瓶体积

    ETHANOL_VOLUME = 10         # 乙醇清洗体积
    ETHANOL_WAIT = 50           # 乙醇清洗等待时间
    ETHANOL_DRAIN = 40          # 乙醇清洗后排废体积
    ETHANOL_PRODUCT = 40        # 乙醇清洗后产物转移体积

    HCL_FIRST = 8               # 盐酸第一次体积
    HCL_SECOND = 2              # 盐酸第二次体积
    HCL_FILTRATE1 = 5           # 盐酸步骤滤液1体积
    HCL_FILTRATE2 = 10          # 盐酸步骤滤液2体积
    HCL_FILTRATE3 = 10          # 盐酸步骤滤液3体积
    HCL_WAIT = 30               # 盐酸步骤等待时间
    HCL_DRAIN = 40              # 盐酸步骤后排废体积

    VACUUM_TIME = 10            # 标准抽滤时间

    # 端口定义（严格匹配图片 0-7）
    PORT_ETHANOL = 0
    PORT_FILTRATE = 1
    PORT_FUNNEL = 2
    PORT_COLD_WATER = 3
    PORT_REACTOR = 4
    PORT_HCL = 5
    PORT_WASTE = 6
    PORT_NAHCO3 = 7


# ============================================================
# 阿司匹林合成器（轻量版）
# ============================================================
class AspirinSynthesizer:
    """阿司匹林合成控制器 - 轻量简洁版 v11.0"""

    def __init__(self, test_mode=False, auto_confirm=False):
        """
        初始化合成器
        Args:
            test_mode: 测试模式（缩短等待时间）
            auto_confirm: 自动确认（跳过人工确认）
        """
        self.config = ExperimentConfig()
        self.test_mode = test_mode
        self.auto_confirm = auto_confirm
        self.mcs = None
        self.step_count = 0
        self.emergency_stop = False
        self._init_controller()

    def _init_controller(self):
        """初始化硬件控制器"""
        if not MAS_AVAILABLE:
            print("⚠ MAS_v11模块不可用，使用模拟模式")
            self.mcs = MAS()
            return
        try:
            self.mcs = MAS.MAS(test_flag=self.test_mode)
            print("✓ MAS_v11控制器初始化成功")
        except Exception as e:
            print(f"✗ MAS_v11控制器初始化失败: {e}")
            if not self.test_mode:
                sys.exit(1)
            print("切换到模拟模式")
            self.mcs = MAS()

    def confirm(self, message):
        """操作确认（融合v2简洁风格）"""
        if self.auto_confirm:
            print(f"[自动确认] {message}")
            return True
        print(f"\n{'='*50}")
        print(f"[确认] {message}")
        print(f"{'='*50}")
        response = input("确认执行? (y/n): ").strip().lower()
        return response == 'y' or response == 'yes'

    def wait(self, seconds, message=""):
        """安全等待"""
        if message:
            print(f"等待 {seconds} 秒: {message}")
        if self.test_mode:
            seconds = min(seconds, 5)
        for i in range(seconds):
            if self.emergency_stop:
                print("! 紧急停止，中断等待")
                return False
            time.sleep(1)
            if i % 10 == 0 and seconds > 10:
                print(f"  ... 已等待 {i}/{seconds} 秒")
        return True

    def log_step(self, step_name, detail=""):
        """记录步骤（v2简洁风格）"""
        self.step_count += 1
        print(f"\n{'='*60}")
        print(f"步骤 {self.step_count}: {step_name}")
        if detail:
            print(f"详情: {detail}")
        print(f"{'='*60}")
        logging.info(f"步骤{self.step_count}: {step_name} - {detail}")

    # ============================================================
    # Step 1: 粗产物制备
    # ============================================================
    def step1_crude_product(self):
        """粗产物制备：手动加料 + 80℃/200rpm/15min"""
        self.log_step("粗产物制备", "手动加料 + 加热搅拌")
        print("\n[手动操作] 请将以下原料加入反应瓶(端口4):")
        print("  1. 1.38g 水杨酸固体")
        print("  2. 5.0mL 乙酸酐溶液")
        print("  3. 2滴 浓硫酸催化剂")
        if not self.confirm("已完成手动加料，是否继续?"):
            print("用户取消，实验终止")
            return False
        try:
            print(f"\n开启加热搅拌器: {self.config.REACTION_TEMP}℃, {self.config.REACTION_RPM}rpm")
            self.mcs.hms(self.mcs.ch340_list[0], self.config.REACTION_TEMP, self.config.REACTION_RPM)
            print("监测温度...")
            self.mcs.detect_temp(self.mcs.ch340_list[0], self.config.REACTION_TEMP)
            print(f"\n反应进行中... {self.config.REACTION_TIME}秒 ({self.config.REACTION_TIME//60}分钟)")
            if not self.wait(self.config.REACTION_TIME, "反应保温"):
                return False
            print("\n关闭加热搅拌器")
            self.mcs.hms(self.mcs.ch340_list[0], 0, 0)
            print("✓ 粗产物制备完成")
            return True
        except Exception as e:
            print(f"✗ 粗产物制备失败: {e}")
            try:
                self.mcs.hms(self.mcs.ch340_list[0], 0, 0)
            except:
                pass
            return False

    # ============================================================
    # Step 2: 冷水第一次洗涤
    # ============================================================
    def step2_cold_wash1(self):
        """冷水第一次洗涤"""
        self.log_step("冷水第一次洗涤", "40mL冷水 + 20mL产物 + 36mL滤液×2")
        try:
            print(f"\n① 冷水加入砂芯漏斗: {self.config.COLD_WASH1_WATER}mL")
            self.mcs.move_liquid(self.config.PORT_COLD_WATER, self.config.PORT_FUNNEL,
                                 self.config.COLD_WASH1_WATER, over_air=True)
            print(f"② 反应产物加入砂芯漏斗: {self.config.COLD_WASH1_PRODUCT}mL")
            self.mcs.move_liquid(self.config.PORT_REACTOR, self.config.PORT_FUNNEL,
                                 self.config.COLD_WASH1_PRODUCT, over_air=True)
            print("③ 开启置顶搅拌")
            self.mcs.stir(servo_id=20, speed=600)
            print(f"④ 滤液加入砂芯漏斗(一次): {self.config.COLD_WASH1_FILTRATE}mL")
            self.mcs.move_liquid(self.config.PORT_FILTRATE, self.config.PORT_FUNNEL,
                                 self.config.COLD_WASH1_FILTRATE, over_air=True)
            print(f"⑤ 等待 {self.config.COLD_WASH1_WAIT} 秒")
            if not self.wait(self.config.COLD_WASH1_WAIT, "洗涤反应"):
                return False
            print(f"⑥ 滤液加入砂芯漏斗(二次): {self.config.COLD_WASH1_FILTRATE}mL")
            self.mcs.move_liquid(self.config.PORT_FILTRATE, self.config.PORT_FUNNEL,
                                 self.config.COLD_WASH1_FILTRATE, over_air=True)
            print(f"⑦ 抽滤 {self.config.VACUUM_TIME} 秒")
            self.mcs.VF(times=self.config.VACUUM_TIME)
            print("✓ 冷水第一次洗涤完成")
            return True
        except Exception as e:
            print(f"✗ 冷水第一次洗涤失败: {e}")
            return False

    # ============================================================
    # Step 3: 冷水第二次洗涤
    # ============================================================
    def step3_cold_wash2(self):
        """冷水第二次洗涤"""
        self.log_step("冷水第二次洗涤", "10mL冷水 + 抽滤 + 60mL排废")
        try:
            print(f"\n① 冷水加入砂芯漏斗: {self.config.COLD_WASH2_WATER}mL")
            self.mcs.move_liquid(self.config.PORT_COLD_WATER, self.config.PORT_FUNNEL,
                                 self.config.COLD_WASH2_WATER, over_air=True)
            print(f"② 抽滤 {self.config.VACUUM_TIME} 秒")
            self.mcs.VF(times=self.config.VACUUM_TIME)
            print("③ 关闭置顶搅拌")
            self.mcs.stir(servo_id=20, speed=0)
            print(f"④ 滤液排废: {self.config.COLD_WASH2_DRAIN}mL")
            self.mcs.move_liquid(self.config.PORT_FILTRATE, self.config.PORT_WASTE,
                                 self.config.COLD_WASH2_DRAIN, over_air=True)
            print("✓ 冷水第二次洗涤完成")
            return True
        except Exception as e:
            print(f"✗ 冷水第二次洗涤失败: {e}")
            return False

    # ============================================================
    # Step 4: 饱和碳酸氢钠溶解
    # ============================================================
    def step4_nahco3_dissolution(self):
        """饱和碳酸氢钠溶解粗产物"""
        self.log_step("饱和碳酸氢钠溶解", "24mL NaHCO3 + 20mL滤液×2 + 40mL转反应瓶")
        try:
            print(f"\n① 饱和碳酸氢钠加入砂芯漏斗: {self.config.NAHCO3_VOLUME}mL")
            self.mcs.move_liquid(self.config.PORT_NAHCO3, self.config.PORT_FUNNEL,
                                 self.config.NAHCO3_VOLUME, over_air=True)
            print("② 开启置顶搅拌")
            self.mcs.stir(servo_id=20, speed=600)
            print(f"③ 滤液加入砂芯漏斗(一次): {self.config.NAHCO3_FILTRATE}mL")
            self.mcs.move_liquid(self.config.PORT_FILTRATE, self.config.PORT_FUNNEL,
                                 self.config.NAHCO3_FILTRATE, over_air=True)
            print(f"④ 等待 {self.config.NAHCO3_WAIT} 秒")
            if not self.wait(self.config.NAHCO3_WAIT, "NaHCO3溶解反应"):
                return False
            print(f"⑤ 滤液加入砂芯漏斗(二次): {self.config.NAHCO3_FILTRATE}mL")
            self.mcs.move_liquid(self.config.PORT_FILTRATE, self.config.PORT_FUNNEL,
                                 self.config.NAHCO3_FILTRATE, over_air=True)
            print(f"⑥ 抽滤 {self.config.VACUUM_TIME} 秒")
            self.mcs.VF(times=self.config.VACUUM_TIME)
            print("⑦ 关闭置顶搅拌")
            self.mcs.stir(servo_id=20, speed=0)
            print(f"⑧ 滤液转入反应瓶: {self.config.NAHCO3_TO_REACTOR}mL")
            self.mcs.move_liquid(self.config.PORT_FILTRATE, self.config.PORT_REACTOR,
                                 self.config.NAHCO3_TO_REACTOR, over_air=True)
            print("✓ 饱和碳酸氢钠溶解完成")
            return True
        except Exception as e:
            print(f"✗ 饱和碳酸氢钠溶解失败: {e}")
            return False

    # ============================================================
    # Step 5: 乙醇清洗
    # ============================================================
    def step5_ethanol_wash(self):
        """乙醇清洗砂芯漏斗"""
        self.log_step("乙醇清洗", "10mL乙醇 + 50s搅拌 + 抽滤 + 40mL排废 + 40mL产物转移")
        try:
            print(f"\n① 乙醇加入砂芯漏斗: {self.config.ETHANOL_VOLUME}mL")
            self.mcs.move_liquid(self.config.PORT_ETHANOL, self.config.PORT_FUNNEL,
                                 self.config.ETHANOL_VOLUME, over_air=True)
            print("② 开启置顶搅拌器")
            self.mcs.stir(servo_id=20, speed=300)
            print(f"③ 等待 {self.config.ETHANOL_WAIT} 秒")
            if not self.wait(self.config.ETHANOL_WAIT, "乙醇清洗"):
                return False
            print(f"④ 抽滤 {self.config.VACUUM_TIME} 秒")
            self.mcs.VF(times=self.config.VACUUM_TIME)
            print("⑤ 关闭置顶搅拌器")
            self.mcs.stir(servo_id=20, speed=0)
            print(f"⑥ 滤液排废: {self.config.ETHANOL_DRAIN}mL")
            self.mcs.move_liquid(self.config.PORT_FILTRATE, self.config.PORT_WASTE,
                                 self.config.ETHANOL_DRAIN, over_air=True)
            print("⑦ 清空管路")
            self.mcs.clear()
            print(f"⑧ 反应产物转入砂芯漏斗: {self.config.ETHANOL_PRODUCT}mL")
            self.mcs.move_liquid(self.config.PORT_REACTOR, self.config.PORT_FUNNEL,
                                 self.config.ETHANOL_PRODUCT, over_air=True)
            print("⑨ 再次清空管路")
            self.mcs.clear()
            print("✓ 乙醇清洗完成")
            return True
        except Exception as e:
            print(f"✗ 乙醇清洗失败: {e}")
            return False

    # ============================================================
    # Step 6: 盐酸洗涤
    # ============================================================
    def step6_hcl_wash(self):
        """盐酸酸化洗涤粗产物"""
        self.log_step("盐酸酸化洗涤", "8mL+2mL HCl + 滤液5+10+10mL + 排废")
        try:
            print(f"\n① 盐酸加入砂芯漏斗(一次): {self.config.HCL_FIRST}mL")
            self.mcs.move_liquid(self.config.PORT_HCL, self.config.PORT_FUNNEL,
                                 self.config.HCL_FIRST, over_air=True)
            print("② 开启置顶搅拌器")
            self.mcs.stir(servo_id=20, speed=300)
            print(f"③ 等待 {self.config.HCL_WAIT} 秒")
            if not self.wait(self.config.HCL_WAIT, "酸化反应"):
                return False
            print(f"④ 盐酸加入砂芯漏斗(二次): {self.config.HCL_SECOND}mL")
            self.mcs.move_liquid(self.config.PORT_HCL, self.config.PORT_FUNNEL,
                                 self.config.HCL_SECOND, over_air=True)
            print(f"⑤ 滤液转入砂芯漏斗(一次): {self.config.HCL_FILTRATE1}mL")
            self.mcs.move_liquid(self.config.PORT_FILTRATE, self.config.PORT_FUNNEL,
                                 self.config.HCL_FILTRATE1, over_air=True)
            print(f"   抽滤 {self.config.VACUUM_TIME} 秒")
            self.mcs.VF(times=self.config.VACUUM_TIME)
            print(f"⑥ 滤液转入砂芯漏斗(二次): {self.config.HCL_FILTRATE2}mL")
            self.mcs.move_liquid(self.config.PORT_FILTRATE, self.config.PORT_FUNNEL,
                                 self.config.HCL_FILTRATE2, over_air=True)
            print(f"⑦ 等待 {self.config.HCL_WAIT} 秒")
            if not self.wait(self.config.HCL_WAIT, "酸化反应"):
                return False
            print(f"⑧ 抽滤 {self.config.VACUUM_TIME} 秒")
            self.mcs.VF(times=self.config.VACUUM_TIME)
            print(f"⑨ 滤液转入砂芯漏斗(三次): {self.config.HCL_FILTRATE3}mL")
            self.mcs.move_liquid(self.config.PORT_FILTRATE, self.config.PORT_FUNNEL,
                                 self.config.HCL_FILTRATE3, over_air=True)
            print(f"⑩ 等待 {self.config.HCL_WAIT} 秒")
            if not self.wait(self.config.HCL_WAIT, "酸化反应"):
                return False
            print(f"⑪ 抽滤 {self.config.VACUUM_TIME} 秒")
            self.mcs.VF(times=self.config.VACUUM_TIME)
            print("⑫ 关闭置顶搅拌器")
            self.mcs.stir(servo_id=20, speed=0)
            print(f"⑬ 滤液排废: {self.config.HCL_DRAIN}mL")
            self.mcs.move_liquid(self.config.PORT_FILTRATE, self.config.PORT_WASTE,
                                 self.config.HCL_DRAIN, over_air=True)
            print("⑭ 清空管路")
            self.mcs.clear()
            print("✓ 盐酸酸化洗涤完成")
            return True
        except Exception as e:
            print(f"✗ 盐酸酸化洗涤失败: {e}")
            return False

    # ============================================================
    # Step 7: 产物收集
    # ============================================================
    def step7_collection(self):
        """产物收集与表征"""
        self.log_step("产物收集与表征", "手动操作")
        print("\n[手动操作] 请完成以下步骤:")
        print("  1. 取下砂芯漏斗(端口2)")
        print("  2. 用药勺小心刮下白色阿司匹林晶体")
        print("  3. 收集于洁净烧杯中")
        print("  4. 置于烘箱 60℃ 烘干 30 分钟")
        print("  5. 待恢复室温后用分析天平称量")
        print("  6. 计算产率: (实际质量/理论质量) × 100%")
        print("  7. 可用熔点仪/红外光谱/液相色谱表征")
        if not self.confirm("是否已完成产物收集?"):
            print("等待产物收集...")
        print("✓ 实验完成")
        return True

    # ============================================================
    # 主流程
    # ============================================================
    def run(self):
        """执行完整合成流程"""
        print("\n" + "="*60)
        print("  阿司匹林合成自动化程序 v11.0 (轻量简洁版)")
        print("  MLabs智能合成器")
        print("="*60)
        print("\n端口映射:")
        print("  0:乙醇  1:滤液  2:砂芯漏斗  3:冷水")
        print("  4:反应瓶  5:盐酸  6:废液  7:饱和碳酸氢钠")
        print("="*60 + "\n")
        if not self.confirm("确认开始阿司匹林合成实验?"):
            print("实验取消")
            return False
        steps = [
            ("粗产物制备", self.step1_crude_product),
            ("冷水第一次洗涤", self.step2_cold_wash1),
            ("冷水第二次洗涤", self.step3_cold_wash2),
            ("饱和碳酸氢钠溶解", self.step4_nahco3_dissolution),
            ("乙醇清洗", self.step5_ethanol_wash),
            ("盐酸酸化洗涤", self.step6_hcl_wash),
            ("产物收集", self.step7_collection),
        ]
        for i, (name, step_func) in enumerate(steps, 1):
            print(f"\n{'>'*60}")
            print(f">>> 开始执行: {name} ({i}/{len(steps)})")
            print(f"{'>'*60}")
            success = step_func()
            if not success:
                print(f"\n!!! 步骤 '{name}' 失败，实验终止 !!!")
                self.emergency_stop = True
                self._shutdown()
                return False
        print("\n" + "="*60)
        print("  🎉 阿司匹林合成实验全部完成!")
        print("="*60)
        self._shutdown()
        return True

    def _shutdown(self):
        """安全关闭"""
        print("\n执行安全关闭...")
        try:
            if self.mcs and self.mcs.ch340_list:
                self.mcs.hms(self.mcs.ch340_list[0], 0, 0)
        except:
            pass
        try:
            if self.mcs and self.mcs.servo and self.mcs.default_ser is not None:
                self.mcs.stir(servo_id=20, speed=0)
        except:
            pass
        try:
            if self.mcs and self.mcs.servo and self.mcs.default_ser is not None:
                self.mcs.servo.send_command(self.mcs.default_ser, 'PU|1,')
        except:
            pass
        print("✓ 安全关闭完成")


# ============================================================
# 命令行入口
# ============================================================
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="阿司匹林合成自动化程序 - 轻量简洁版 v11.0")
    parser.add_argument("--test", action="store_true", help="测试模式（缩短等待）")
    parser.add_argument("--auto", action="store_true", help="自动确认（跳过人工确认）")
    args = parser.parse_args()
    synthesizer = AspirinSynthesizer(test_mode=args.test, auto_confirm=args.auto)
    synthesizer.run()
