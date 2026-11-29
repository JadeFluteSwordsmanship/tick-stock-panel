Option Explicit

Dim shell, fso, root, dataDir, logDir, logFile, syncScript
Dim pythonExe, gitExe, commandBody, commandLine, exitCode, detail

Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

root = fso.GetParentFolderName(WScript.ScriptFullName)
dataDir = fso.BuildPath(root, "data")
logDir = fso.BuildPath(dataDir, "logs")
logFile = fso.BuildPath(logDir, "data-sync.log")
syncScript = fso.BuildPath(fso.BuildPath(root, "scripts"), "tsp_data_sync.py")

pythonExe = FindTspPython(fso, shell)
If Len(pythonExe) = 0 Then
    AbortSync "Conda environment 'tsp' was not found."
End If

gitExe = FindGit(fso, shell)
If Len(gitExe) = 0 Then
    AbortSync "Git was not found."
End If
shell.Environment("PROCESS")("TSP_GIT_EXE") = gitExe

If Not fso.FileExists(syncScript) Then
    AbortSync "User data sync helper is missing:" & vbCrLf & syncScript
End If

EnsureFolder fso, logDir
commandBody = Quote(pythonExe) & " " & Quote(syncScript) & " push" & _
    " 1>" & Quote(logFile) & " 2>&1"
commandLine = Quote(shell.ExpandEnvironmentStrings("%ComSpec%")) & _
    " /D /S /C " & Quote(commandBody)
shell.CurrentDirectory = root
exitCode = shell.Run(commandLine, 0, True)
detail = ReadText(fso, logFile)

If exitCode <> 0 Then
    If Len(detail) = 0 Then detail = "See data\logs\data-sync.log for details."
    MsgBox detail, vbCritical, "TSP data sync failed"
    WScript.Quit exitCode
End If

If Len(detail) = 0 Then detail = "Portable user data is already up to date."
MsgBox detail, vbInformation, "TSP data sync completed"
WScript.Quit 0

Function Quote(value)
    Quote = Chr(34) & value & Chr(34)
End Function

Function ReadText(fs, path)
    Dim stream
    ReadText = ""
    If Not fs.FileExists(path) Then Exit Function
    On Error Resume Next
    Set stream = fs.OpenTextFile(path, 1, False)
    If Err.Number = 0 Then
        ReadText = Trim(stream.ReadAll)
        stream.Close
    End If
    Err.Clear
    On Error GoTo 0
End Function

Function FindTspPython(fs, ws)
    Dim candidates, candidate, condaExe, condaRoot
    FindTspPython = ""

    condaExe = ws.ExpandEnvironmentStrings("%CONDA_EXE%")
    If InStr(condaExe, "%") = 0 And fs.FileExists(condaExe) Then
        condaRoot = fs.GetParentFolderName(fs.GetParentFolderName(condaExe))
        candidate = fs.BuildPath(condaRoot, "envs\tsp\python.exe")
        If fs.FileExists(candidate) Then
            FindTspPython = candidate
            Exit Function
        End If
    End If

    candidates = Array( _
        "D:\ProgramData\anaconda3\envs\tsp\python.exe", _
        "C:\ProgramData\anaconda3\envs\tsp\python.exe", _
        ws.ExpandEnvironmentStrings("%USERPROFILE%\anaconda3\envs\tsp\python.exe"), _
        ws.ExpandEnvironmentStrings("%USERPROFILE%\miniconda3\envs\tsp\python.exe") _
    )

    For Each candidate In candidates
        If fs.FileExists(candidate) Then
            FindTspPython = candidate
            Exit Function
        End If
    Next
End Function

Function FindGit(fs, ws)
    Dim candidates, candidate, versionsDir, versionsFolder, subFolder
    FindGit = ""

    candidates = Array( _
        ws.ExpandEnvironmentStrings("%ProgramFiles%\Git\cmd\git.exe"), _
        ws.ExpandEnvironmentStrings("%ProgramFiles%\Git\bin\git.exe"), _
        ws.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Git\cmd\git.exe"), _
        ws.ExpandEnvironmentStrings("%USERPROFILE%\scoop\apps\git\current\cmd\git.exe") _
    )

    For Each candidate In candidates
        If fs.FileExists(candidate) Then
            FindGit = candidate
            Exit Function
        End If
    Next

    versionsDir = ws.ExpandEnvironmentStrings("%USERPROFILE%\.workbuddy\binaries\PortableGit\versions")
    If fs.FolderExists(versionsDir) Then
        Set versionsFolder = fs.GetFolder(versionsDir)
        For Each subFolder In versionsFolder.SubFolders
            candidate = fs.BuildPath(subFolder.Path, "bin\git.exe")
            If fs.FileExists(candidate) Then
                FindGit = candidate
            End If
        Next
    End If
End Function

Sub EnsureFolder(fs, folderPath)
    Dim parentPath
    If fs.FolderExists(folderPath) Then Exit Sub
    parentPath = fs.GetParentFolderName(folderPath)
    If Len(parentPath) > 0 And Not fs.FolderExists(parentPath) Then
        EnsureFolder fs, parentPath
    End If
    fs.CreateFolder folderPath
End Sub

Sub AbortSync(message)
    MsgBox message, vbCritical, "TSP data sync failed"
    WScript.Quit 1
End Sub
