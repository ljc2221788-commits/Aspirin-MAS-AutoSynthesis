# Aspirin-MAS-AutoSynthesis

**First Prize — Hubei Provincial College Chemistry Innovation Experiment Design Competition**  
Automated acetylsalicylic acid (aspirin) synthesis control and multi-agent scheduling workflow on the MLabs MAS architecture (achieving a **79.4% experimental yield**).

## Quick Start (Windows)
1. Ensure **Python 3.9+** is installed and added to your system `PATH`.
2. Double-click **`Start_Aspirin_MAS.bat`** directly in Windows Explorer.
3. Choose option **`[1]`** to run the offline PC sandbox simulation without physical lab hardware, or **`[2]`** to launch the full MAS backend + synthesis controller.

## Repository Structure
- `Start_Aspirin_MAS.bat` — Windows one-click cold-start launcher with environment checks.
- `aspirin_v11.py` — Core automated synthesis controller & reaction parameter scheduling logic.
- `MAS_v11.py` — Multi-agent coordination backend service.
- `阿司匹林_v11.py` — Lightweight Chinese MAS entry module.
- `perfect_pc_sandbox.py` — Local PC hardware-free sandbox simulator.
- `mega_test_launcher.py` — Automated integration test runner.