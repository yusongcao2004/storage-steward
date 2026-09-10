on run
    set userHome to POSIX path of (path to home folder)
    set runtimePython to userHome & "Documents/Codex/StorageStewardRuntime/venv/bin/python"
    set appPath to POSIX path of (path to me)
    try
        do shell script "cd " & quoted form of (appPath & "/../..") & " && " & quoted form of runtimePython & " -m steward.launch open"
    on error errorMessage
        display alert "Storage Steward could not start" message ("Run scripts/bootstrap.py first and keep the app inside this repository's build directory." & return & errorMessage) as critical
    end try
end run

