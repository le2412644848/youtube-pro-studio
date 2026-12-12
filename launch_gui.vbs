Set fso = CreateObject("Scripting.FileSystemObject")
Set ws = CreateObject("WScript.Shell")
ws.CurrentDirectory = fso.GetParentFolderName(WScript.ScriptFullName)
' 优先 PATH 中的 pythonw，缺失时回退到 py 启动器
On Error Resume Next
ws.Run "pythonw.exe yt_gui.py", 0, False
If Err.Number <> 0 Then
    Err.Clear
    ws.Run "pyw -3 yt_gui.py", 0, False
End If
