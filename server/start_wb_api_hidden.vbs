' Start wb_api (phone bridge, port 8210) with NO visible console window.
Dim sh
Set sh = CreateObject("WScript.Shell")
sh.Run "cmd /c ""<WB_ROOT>\start_wb_api.cmd""", 0, False
