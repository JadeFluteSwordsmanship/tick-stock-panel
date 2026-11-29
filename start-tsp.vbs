Option Explicit

Const BACKEND_PORT = 3018
Const FRONTEND_PORT = 3011
Const STARTUP_TIMEOUT_STEPS = 180

Dim shell, fso, root, backendDir, frontendDir, envFile, logDir, syncScript
Dim pythonExe, nodeExe, gitExe, viteScript, backendUrl, frontendUrl
Dim backendCommand, frontendCommand, commandBody, attempt, syncExit

Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

root = fso.GetParentFolderName(WScript.ScriptFullName)
backendDir = fso.BuildPath(root, "backend")
frontendDir = fso.BuildPath(root, "frontend")
envFile = fso.BuildPath(root, ".env")
logDir = fso.BuildPath(fso.BuildPath(root, "data"), "logs")
syncScript = fso.BuildPath(fso.BuildPath(root, "scripts"), "tsp_data_sync.py")
backendUrl = "http://127.0.0.1:" & BACKEND_PORT & "/health"
frontendUrl = "http://127.0.0.1:" & FRONTEND_PORT & "/"

pythonExe = FindTspPython(fso, shell)
If Len(pythonExe) = 0 Then
    AbortLaunch "Conda environment 'tsp' was not found."
End If

nodeExe = FindNode(fso, shell)
If Len(nodeExe) = 0 Then
    AbortLaunch "Node.js was not found."
End If

gitExe = FindGit(fso, shell)
If Len(gitExe) = 0 Then
    AbortLaunch "Git was not found."
End If
shell.Environment("PROCESS")("TSP_GIT_EXE") = gitExe

viteScript = fso.BuildPath(frontendDir, "node_modules\vite\bin\vite.js")
If Not fso.FileExists(viteScript) Then
    AbortLaunch "Frontend dependencies are missing:" & vbCrLf & viteScript
End If

If Not fso.FileExists(envFile) Then
    If Not fso.FileExists(fso.BuildPath(root, ".env.example")) Then
        AbortLaunch "Neither .env nor .env.example exists."
    End If
    fso.CopyFile fso.BuildPath(root, ".env.example"), envFile, False
End If

EnsureFolder fso, logDir

If Not IsReady(backendUrl) And Not IsReady(frontendUrl) Then
    If Not fso.FileExists(syncScript) Then
        AbortLaunch "User data sync helper is missing:" & vbCrLf & syncScript
    End If
    shell.CurrentDirectory = root
    syncExit = shell.Run(Quote(pythonExe) & " " & Quote(syncScript) & " pull", 0, True)
    If syncExit <> 0 Then
        AbortLaunch "Portable user data could not be synchronized safely."
    End If
End If

If Not IsReady(backendUrl) Then
    commandBody = Quote(pythonExe) & _
        " -m uvicorn app.main:app" & _
        " --env-file " & Quote(envFile) & _
        " --host 127.0.0.1" & _
        " --port " & BACKEND_PORT & _
        " 1>>" & Quote(fso.BuildPath(logDir, "launcher-backend.out.log")) & _
        " 2>>" & Quote(fso.BuildPath(logDir, "launcher-backend.err.log"))
    backendCommand = Quote(shell.ExpandEnvironmentStrings("%ComSpec%")) & _
        " /D /S /C " & Quote(commandBody)
    shell.CurrentDirectory = backendDir
    shell.Run backendCommand, 0, False
End If

If Not IsReady(frontendUrl) Then
    commandBody = "set " & Quote("BACKEND_HOST=127.0.0.1") & _
        " && set " & Quote("BACKEND_PORT=" & BACKEND_PORT) & _
        " && " & Quote(nodeExe) & " " & Quote(viteScript) & _
        " --host 127.0.0.1" & _
        " --port " & FRONTEND_PORT & _
        " 1>>" & Quote(fso.BuildPath(logDir, "launcher-frontend.out.log")) & _
        " 2>>" & Quote(fso.BuildPath(logDir, "launcher-frontend.err.log"))
    frontendCommand = Quote(shell.ExpandEnvironmentStrings("%ComSpec%")) & _
        " /D /S /C " & Quote(commandBody)
    shell.CurrentDirectory = frontendDir
    shell.Run frontendCommand, 0, False
End If

shell.CurrentDirectory = root

For attempt = 1 To STARTUP_TIMEOUT_STEPS
    If IsReady(backendUrl) And IsReady(frontendUrl) Then
        shell.Run frontendUrl, 1, False
        WScript.Quit 0
    End If
    WScript.Sleep 500
Next

AbortLaunch "TSP did not become ready within 90 seconds." & vbCrLf & _
    "Check data\logs\launcher-*.log for details."

Function Quote(value)
    Quote = Chr(34) & value & Chr(34)
End Function

Function IsReady(url)
    Dim request, statusCode
    IsReady = False
    On Error Resume Next
    Set request = CreateObject("WinHttp.WinHttpRequest.5.1")
    request.SetTimeouts 2000, 2000, 2000, 2000
    request.Open "GET", url, False
    request.Send
    If Err.Number = 0 Then
        statusCode = request.Status
        If Err.Number = 0 Then
            IsReady = (statusCode >= 200 And statusCode < 400)
        End If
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

Function FindNode(fs, ws)
    Dim candidate, versionsDir, versionsFolder, subFolder
    FindNode = ""

    candidate = ws.ExpandEnvironmentStrings("%ProgramFiles%\nodejs\node.exe")
    If fs.FileExists(candidate) Then
        FindNode = candidate
        Exit Function
    End If

    versionsDir = ws.ExpandEnvironmentStrings("%USERPROFILE%\.workbuddy\binaries\node\versions")
    If fs.FolderExists(versionsDir) Then
        Set versionsFolder = fs.GetFolder(versionsDir)
        For Each subFolder In versionsFolder.SubFolders
            candidate = fs.BuildPath(subFolder.Path, "node.exe")
            If fs.FileExists(candidate) Then
                FindNode = candidate
            End If
        Next
    End If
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

Sub AbortLaunch(message)
    MsgBox message, vbCritical, "TSP startup failed"
    WScript.Quit 1
End Sub
