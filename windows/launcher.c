/* ShopParser.exe (окно, без консоли) / ShopParser-console.exe (-DCONSOLE: командная строка).
   Запускает встроенный Python с парсером. */
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

static const wchar_t *skip_arg0(const wchar_t *cmd) {
    if (*cmd == L'"') { cmd++; while (*cmd && *cmd != L'"') cmd++; if (*cmd) cmd++; }
    else { while (*cmd && *cmd != L' ' && *cmd != L'\t') cmd++; }
    while (*cmd == L' ' || *cmd == L'\t') cmd++;
    return cmd;
}

static int run(void) {
    wchar_t dir[MAX_PATH * 2];
    if (!GetModuleFileNameW(NULL, dir, MAX_PATH * 2)) return 1;
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;

    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    SetEnvironmentVariableW(L"PYTHONIOENCODING", L"utf-8");
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");
    SetEnvironmentVariableW(L"PYTHONHOME", NULL);
    SetEnvironmentVariableW(L"PYTHONPATH", NULL);
    SetCurrentDirectoryW(dir);

    const wchar_t *args = skip_arg0(GetCommandLineW());
    size_t len = wcslen(dir) * 2 + wcslen(args) + 128;
    wchar_t *cmd = (wchar_t *)malloc(len * sizeof(wchar_t));
#ifdef CONSOLE
    SetConsoleOutputCP(CP_UTF8);
    _snwprintf(cmd, len, L"\"%ls\\python\\python.exe\" \"%ls\\app\\shop_parser.py\" %ls", dir, dir, args);
#else
    _snwprintf(cmd, len, L"\"%ls\\python\\pythonw.exe\" \"%ls\\app\\shop_parser.py\" %ls", dir, dir, args);
#endif
    STARTUPINFOW si; PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si)); si.cb = sizeof(si);
    ZeroMemory(&pi, sizeof(pi));
    if (!CreateProcessW(NULL, cmd, NULL, NULL, TRUE, 0, NULL, dir, &si, &pi)) {
        MessageBoxW(NULL, L"Не удалось запустить программу.\nПроверьте, что архив распакован целиком: папки python и app должны лежать рядом с ShopParser.exe.",
                    L"Shop Parser", MB_ICONERROR);
        free(cmd);
        return 1;
    }
    DWORD code = 0;
#ifdef CONSOLE
    WaitForSingleObject(pi.hProcess, INFINITE);
    GetExitCodeProcess(pi.hProcess, &code);
#else
    /* ждём несколько секунд: если программа сразу упала — покажем сообщение */
    if (WaitForSingleObject(pi.hProcess, 6000) == WAIT_OBJECT_0) {
        GetExitCodeProcess(pi.hProcess, &code);
        if (code != 0)
            MessageBoxW(NULL, L"Программа завершилась с ошибкой.\nПодробности в файле results\\app.log рядом с программой.",
                        L"Shop Parser", MB_ICONERROR);
    }
#endif
    CloseHandle(pi.hProcess); CloseHandle(pi.hThread);
    free(cmd);
    return (int)code;
}

#ifdef CONSOLE
int wmain(void) { return run(); }
#else
int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, PWSTR c, int n) { return run(); }
#endif
