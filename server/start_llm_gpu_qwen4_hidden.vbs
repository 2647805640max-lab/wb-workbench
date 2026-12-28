' Start llama.cpp server (Qwen4-35B-A3B) with NO visible console window.
' Use this instead of double-clicking start_llm_gpu_qwen4.cmd directly:
' a visible console grabs the mouse the moment it is clicked (QuickEdit
' selection mode), which freezes the desktop until Ctrl+Alt+Del.
Dim sh
Set sh = CreateObject("WScript.Shell")
sh.Run "cmd /c ""<WB_ROOT>\start_llm_gpu_qwen4.cmd""", 0, False
