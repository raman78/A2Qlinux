/* questlog_ctl.exe - act on a running Questlog from inside its Wine session.
 *
 * The launcher (a2qlinux/launcher.py) runs this in the game prefix, on the game's Proton (a2qlinux/proton.py):
 *   questlog_ctl.exe hide-tray [--borderless]
 *                                  hide Questlog's own tray icon and optionally remove its main window frame
 *   questlog_ctl.exe window-margin  measure the margin after restoring a minimized or maximized window
 *   questlog_ctl.exe show-tray     show it again (when our icon is gone)
 *   questlog_ctl.exe close-window  close Questlog's main window (what follows is Questlog's closeAction setting)
 *   questlog_ctl.exe end-session   tell Questlog the Windows session is ending
 * All commands above accept a trailing --before=FILETIME to skip newer processes.
 *
 *   questlog_ctl.exe folder-handler status|set|remove
 *                                  the prefix's handler for opening a folder (a2qlinux/open_folders.py)
 *
 * Questlog's tray icon is replaced by a2qlinux/tray.py: under Wine its menu
 * opens only once, because Electron gives up on the menu when it cannot bring
 * its window to the foreground, and Wine's explorer.exe never grants that
 * (docs/ARCHITECTURE.md §6.2). The icon is hidden with the documented per-icon state NIS_HIDDEN,
 * so the tray icons of other programs in the prefix are untouched. Electron
 * owns it through a hidden window of class Electron_NotifyIconHostWindow and
 * gives its first icon the id kBaseIconId (2) + next_icon_id_ (starts at 1);
 * Questlog has one icon.
 *
 * The change is asked of Questlog's own process first, through A2Qlinux's
 * version.dll loaded there (bridge/focus_hook.c): GE-Proton keeps a
 * program's tray icons inside that program's process, where a change from
 * this process cannot reach them. Without an answer from there (a Questlog
 * without that DLL) the change is asked of Wine's tray directly, which
 * works where explorer.exe keeps the icons.
 *
 * When the icon is not found, the message says what Wine holds instead:
 * whether its tray window (Shell_TrayWnd, which every Shell_NotifyIcon call
 * goes to) exists, and which icon ids each host window has. The ids are
 * found with NIM_MODIFY carrying no flags, which Wine's explorer.exe answers
 * for an existing icon without changing it (programs/explorer/systray.c).
 *
 * end-session is what Windows sends at log-off: WM_QUERYENDSESSION, then
 * WM_ENDSESSION. Questlog lets its window close on it, and Electron then ends
 * the browser process at once, without its normal quit. the launcher
 * therefore waits until Questlog has saved before sending it.
 *
 * close-window posts WM_CLOSE, which Questlog treats as a click on the
 * window's X: its closeAction setting decides - "tray" hides the window,
 * "quit" quits Questlog normally, "ask" (the default) asks which.
 *
 * folder-handler: Questlog's "Open Folder" buttons call Electron's
 * shell.openPath, which asks ShellExecuteEx for the verb "explore" of the
 * class "folder". Wine's prefix has no command for that verb, so the call
 * fails with "There is no Windows program configured to open this type of
 * file". `set` writes the command Wine uses for web links (winebrowser.exe,
 * which hands the folder to xdg-open) as HKLM\Software\Classes\folder\shell\
 * explore\command - only if that command is absent; `remove` deletes it only
 * if it still holds exactly what `set` wrote (docs/ARCHITECTURE.md §6.10).
 * The first word printed is the outcome: absent, ours, other, set, removed.
 *
 * Questlog's windows are found by program: owned by a process whose image is
 * Questlog.exe. Every outcome is printed; the exit code is 0 on success. */
#include <windows.h>
#include <shellapi.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define ICON_ID 3
#define HIDE_TRAY_WAIT_MS 60000
#define MAIN_WINDOW_WAIT_MS 10000
#define TRAY_EVENT L"Local\\a2qlinux-tray-%lu-%s"   /* as in focus_hook.c */
#define TRAY_ANSWER_MS 3000
#define PROBE_ICON_IDS 16      /* ids tried on a failure, to say which icons the host window has */

struct search {
    const WCHAR *class_name;   /* NULL: any class */
    int main_only;             /* visible-or-not top-level window that can be activated */
    HWND found[64];
    int count;
};

/* A delayed helper must not target a replacement started after the
 * launcher checked which Questlog processes were running. */
static FILETIME process_cutoff;

static int is_questlog_process(DWORD pid)
{
    WCHAR image[MAX_PATH];
    DWORD size = MAX_PATH;
    const WCHAR *base;
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    int ok;

    if (!process)
        return 0;
    ok = QueryFullProcessImageNameW(process, 0, image, &size);
    if (ok && (process_cutoff.dwLowDateTime || process_cutoff.dwHighDateTime)) {
        FILETIME created, exited, kernel, user;
        ok = GetProcessTimes(process, &created, &exited, &kernel, &user)
             && CompareFileTime(&created, &process_cutoff) <= 0;
    }
    CloseHandle(process);
    if (!ok)
        return 0;
    base = wcsrchr(image, L'\\');
    return lstrcmpiW(base ? base + 1 : image, L"Questlog.exe") == 0;
}

static BOOL CALLBACK collect(HWND w, LPARAM param)
{
    struct search *s = (struct search *)param;
    WCHAR class_name[128];
    DWORD pid = 0;

    if (s->count == (int)(sizeof(s->found) / sizeof(s->found[0])))
        return FALSE;
    GetWindowThreadProcessId(w, &pid);
    if (!pid || !is_questlog_process(pid))
        return TRUE;
    if (s->class_name) {
        if (!GetClassNameW(w, class_name, 128) || wcscmp(class_name, s->class_name))
            return TRUE;
    }
    if (s->main_only) {
        LONG ex = GetWindowLongW(w, GWL_EXSTYLE);
        WCHAR title[64];
        /* The main window: unowned, activatable, not topmost, titled "Questlog".
         * Overlay windows are WS_EX_NOACTIVATE (and owned by the overlay page). */
        if (GetWindow(w, GW_OWNER) || (ex & (WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW))
            || !GetWindowTextW(w, title, 64) || wcscmp(title, L"Questlog"))
            return TRUE;
    }
    s->found[s->count++] = w;
    return TRUE;
}

static int find(struct search *s, const WCHAR *class_name, int main_only)
{
    memset(s, 0, sizeof(*s));
    s->class_name = class_name;
    s->main_only = main_only;
    EnumWindows(collect, (LPARAM)s);
    return s->count;
}

/* Ask Questlog's process, which owns `host`, to change its own icon:
 * 1 done, 0 not found there, -1 nobody listening (no A2Qlinux version.dll), -2 no answer in time. */
static int ask_questlog(HWND host, int hidden)
{
    WCHAR name[96];
    DWORD pid = 0;
    HANDLE request, answers[2];
    int result;

    GetWindowThreadProcessId(host, &pid);
    wsprintfW(name, TRAY_EVENT, pid, hidden ? L"hide" : L"show");
    if (!(request = OpenEventW(EVENT_MODIFY_STATE, FALSE, name)))
        return -1;
    wsprintfW(name, TRAY_EVENT, pid, L"done");
    answers[0] = OpenEventW(SYNCHRONIZE | EVENT_MODIFY_STATE, FALSE, name);
    wsprintfW(name, TRAY_EVENT, pid, L"failed");
    answers[1] = OpenEventW(SYNCHRONIZE | EVENT_MODIFY_STATE, FALSE, name);
    if (!answers[0] || !answers[1])
        result = -1;
    else {
        /* An answer that came after an earlier request had stopped waiting must not count for this one. */
        ResetEvent(answers[0]);
        ResetEvent(answers[1]);
        SetEvent(request);
        DWORD which = WaitForMultipleObjects(2, answers, FALSE, TRAY_ANSWER_MS);
        result = which == WAIT_OBJECT_0 ? 1 : which == WAIT_OBJECT_0 + 1 ? 0 : -2;
    }
    CloseHandle(request);
    if (answers[0])
        CloseHandle(answers[0]);
    if (answers[1])
        CloseHandle(answers[1]);
    return result;
}

static const char *asked_outcome(int asked)
{
    return asked == 0 ? "not found there" : asked == -2 ? "no answer within 3 s"
         : "A2Qlinux's version.dll not loaded in it";
}

static int set_tray_hidden(int hidden)
{
    int asked = -1;
    struct search s;
    DWORD waited = 0, limit = hidden ? HIDE_TRAY_WAIT_MS : 0;
    const char *command = hidden ? "hide-tray" : "show-tray";

    for (;;) {
        find(&s, L"Electron_NotifyIconHostWindow", 0);
        for (int i = 0; i < s.count; i++) {
            NOTIFYICONDATAW data;
            asked = ask_questlog(s.found[i], hidden);
            if (asked == 1) {
                printf("%s: Questlog's tray icon (window %p, id %d) %s, by Questlog's own process.\n", command,
                       (void *)s.found[i], ICON_ID, hidden ? "hidden" : "shown again");
                return 0;
            }
            memset(&data, 0, sizeof(data));
            data.cbSize = sizeof(data);
            data.hWnd = s.found[i];
            data.uID = ICON_ID;
            data.uFlags = NIF_STATE;
            data.dwState = hidden ? NIS_HIDDEN : 0;
            data.dwStateMask = NIS_HIDDEN;
            if (Shell_NotifyIconW(NIM_MODIFY, &data)) {
                printf("%s: Questlog's tray icon (window %p, id %d) %s.\n", command, (void *)s.found[i], ICON_ID,
                       hidden ? "hidden" : "shown again");
                return 0;
            }
        }
        if (waited >= limit)
            break;
        Sleep(500);
        waited += 500;
    }
    printf("%s: Questlog's tray icon was not found within %lu s (%d icon host windows seen", command, limit / 1000,
           s.count);
    if (s.count)
        printf("; asked in Questlog's process: %s", asked_outcome(asked));
    printf("; Wine's tray window %s", FindWindowW(L"Shell_TrayWnd", NULL) ? "present" : "absent");
    for (int i = 0; i < s.count; i++) {
        int any = 0;
        printf("; icon ids of window %p:", (void *)s.found[i]);
        for (UINT id = 1; id <= PROBE_ICON_IDS; id++) {
            NOTIFYICONDATAW data;
            memset(&data, 0, sizeof(data));
            data.cbSize = sizeof(data);
            data.hWnd = s.found[i];
            data.uID = id;
            if (Shell_NotifyIconW(NIM_MODIFY, &data)) {
                printf(" %u", id);
                any = 1;
            }
        }
        if (!any)
            printf(" none of 1-%d", PROBE_ICON_IDS);
    }
    printf(").\n");
    return 1;
}

/* Electron can still reserve a narrow margin. Tell the launcher the exact
 * X window and physical inset. A different layout is left alone. */
static void report_margin(HWND w)
{
    ULONG_PTR xid = (ULONG_PTR)GetPropW(w, L"__wine_x11_whole_window");
    RECT outer, client;
    POINT origin = {0, 0};
    if (!xid || (GetWindowLongW(w, GWL_STYLE) & (WS_CAPTION | WS_THICKFRAME)))
        return;
    if (IsZoomed(w) || IsIconic(w)) {
        printf("borderless: X11 window %lu, margin deferred.\n", (unsigned long)xid);
        return;
    }
    /* This command exits immediately after reporting the measurement. */
    SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE);
    if (!GetWindowRect(w, &outer) || !GetClientRect(w, &client) || !ClientToScreen(w, &origin))
        return;
    LONG margin = origin.x - outer.left;
    if (margin > 0 && origin.y == outer.top && outer.right - origin.x - client.right == margin
        && outer.bottom - origin.y - client.bottom == margin)
        printf("borderless: X11 window %lu, margin %ld.\n", (unsigned long)xid, margin);
}

/* Electron draws its own title bar. With Wine's decorations disabled the
 * standard resize frame can still show through on the other three sides.
 * The window can start hidden and can appear a little after the tray icon. */
static void remove_window_frame(void)
{
    struct search s;
    for (DWORD waited = 0; !find(&s, L"Chrome_WidgetWin_1", 1) && waited < MAIN_WINDOW_WAIT_MS; waited += 250)
        Sleep(250);
    if (s.count != 1) {
        printf("borderless: expected one Questlog main window, found %d.\n", s.count);
        return;
    }

    HWND w = s.found[0];
    LONG frame = WS_CAPTION | WS_THICKFRAME;
    LONG style = GetWindowLongW(w, GWL_STYLE);
    if ((style & frame) != frame) {
        printf("borderless: no standard frame to remove.\n");
        report_margin(w);
        return;
    }

    UINT flags = SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE;
    if (!SetWindowLongW(w, GWL_STYLE, style & ~frame)) {
        printf("borderless: could not change the window style (error %lu).\n", GetLastError());
        return;
    }
    if (!SetWindowPos(w, NULL, 0, 0, 0, 0, flags)) {
        printf("borderless: could not refresh the window frame (error %lu).\n", GetLastError());
        if (GetWindowLongW(w, GWL_STYLE) == (style & ~frame))
            SetWindowLongW(w, GWL_STYLE, style);
        return;
    }
    printf("borderless: removed the frame from Questlog's main window.\n");
    report_margin(w);
}

static int close_window(void)
{
    struct search s;

    if (find(&s, NULL, 1) != 1) {
        printf("close-window: expected one Questlog main window, found %d.\n", s.count);
        return 1;
    }
    if (!PostMessageW(s.found[0], WM_CLOSE, 0, 0)) {
        printf("close-window: could not request closure (error %lu).\n", GetLastError());
        return 1;
    }
    printf("close-window: asked Questlog's main window to close.\n");
    return 0;
}

static int end_session(void)
{
    struct search s;
    DWORD_PTR answer = 0;

    if (find(&s, NULL, 1) != 1) {
        printf("end-session: expected one Questlog main window, found %d.\n", s.count);
        return 1;
    }
    /* Electron answers on its main window and then ends the process from
     * WM_ENDSESSION, so the second call is expected to see the window go. */
    if (!SendMessageTimeoutW(s.found[0], WM_QUERYENDSESSION, 0, ENDSESSION_LOGOFF, SMTO_ABORTIFHUNG, 5000, &answer)) {
        printf("end-session: Questlog did not answer the session-end query (error %lu).\n", GetLastError());
        return 1;
    }
    if (!answer) {
        printf("end-session: Questlog refused to end the session.\n");
        return 1;
    }
    SendMessageTimeoutW(s.found[0], WM_ENDSESSION, TRUE, ENDSESSION_LOGOFF, SMTO_ABORTIFHUNG, 5000, &answer);
    printf("end-session: sent to Questlog's main window %p.\n", (void *)s.found[0]);
    return 0;
}

#define HANDLER_KEY L"Software\\Classes\\folder\\shell\\explore\\command"
#define HANDLER_PARENT L"Software\\Classes\\folder\\shell"
#define HANDLER_VERB L"explore"
#define HANDLER_VALUE L"\"C:\\windows\\system32\\winebrowser.exe\" \"%1\""

/* The handler's default value: 0 absent, 1 ours, 2 something else (in `value`), -1 error. */
static int read_handler(WCHAR *value, DWORD size)
{
    HKEY key;
    DWORD type = 0, bytes = size * sizeof(WCHAR);
    LONG status = RegOpenKeyExW(HKEY_LOCAL_MACHINE, HANDLER_KEY, 0, KEY_QUERY_VALUE, &key);

    value[0] = 0;
    if (status == ERROR_FILE_NOT_FOUND)
        return 0;
    if (status != ERROR_SUCCESS) {
        printf("error: HKLM\\%ls could not be opened (error %ld).\n", HANDLER_KEY, status);
        return -1;
    }
    status = RegQueryValueExW(key, NULL, NULL, &type, (BYTE *)value, &bytes);
    RegCloseKey(key);
    if (status == ERROR_FILE_NOT_FOUND)
        return 2;                       /* a key without a default value is someone else's too */
    if (status != ERROR_SUCCESS) {
        printf("error: HKLM\\%ls could not be read (error %ld).\n", HANDLER_KEY, status);
        return -1;
    }
    value[size - 1] = 0;
    return (type == REG_SZ || type == REG_EXPAND_SZ) && !wcscmp(value, HANDLER_VALUE) ? 1 : 2;
}

static int folder_handler(const WCHAR *action)
{
    WCHAR value[512];
    int state = read_handler(value, 512);
    HKEY key;
    LONG status;

    if (state < 0)
        return 1;
    if (!wcscmp(action, L"status")) {
        if (state == 0)
            printf("absent: no command opens folders for \"explore\".\n");
        else if (state == 1)
            printf("ours: folders open through winebrowser.exe (%ls).\n", HANDLER_VALUE);
        else
            printf("other: HKLM\\%ls holds %ls; left as it is.\n", HANDLER_KEY, value[0] ? value : L"no command");
        return 0;
    }
    if (!wcscmp(action, L"set")) {
        if (state == 1) {
            printf("ours: folders already open through winebrowser.exe.\n");
            return 0;
        }
        if (state == 2) {
            printf("other: HKLM\\%ls holds %ls; left as it is.\n", HANDLER_KEY, value[0] ? value : L"no command");
            return 0;
        }
        status = RegCreateKeyExW(HKEY_LOCAL_MACHINE, HANDLER_KEY, 0, NULL, 0, KEY_SET_VALUE, NULL, &key, NULL);
        if (status == ERROR_SUCCESS) {
            status = RegSetValueExW(key, NULL, 0, REG_SZ, (const BYTE *)HANDLER_VALUE, sizeof(HANDLER_VALUE));
            RegCloseKey(key);
        }
        if (status != ERROR_SUCCESS) {
            printf("error: HKLM\\%ls could not be written (error %ld).\n", HANDLER_KEY, status);
            return 1;
        }
        printf("set: folders now open through winebrowser.exe (%ls).\n", HANDLER_VALUE);
        return 0;
    }
    /* remove */
    if (state != 1) {
        if (state == 0)
            printf("absent: nothing to remove.\n");
        else
            printf("other: HKLM\\%ls holds %ls, not what set wrote; left as it is.\n", HANDLER_KEY,
                   value[0] ? value : L"no command");
        return 0;
    }
    /* `command`, then the verb's key `explore` if nothing else is left in it
     * (set made both; anything added there since is someone else's). */
    status = RegOpenKeyExW(HKEY_LOCAL_MACHINE, HANDLER_PARENT L"\\" HANDLER_VERB, 0, KEY_ALL_ACCESS, &key);
    if (status == ERROR_SUCCESS) {
        DWORD subkeys = 1, values = 1;
        status = RegDeleteKeyW(key, L"command");
        if (status == ERROR_SUCCESS && RegQueryInfoKeyW(key, NULL, NULL, NULL, &subkeys, NULL, NULL, &values,
                                                        NULL, NULL, NULL, NULL) == ERROR_SUCCESS
            && !subkeys && !values) {
            HKEY parent;
            if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, HANDLER_PARENT, 0, KEY_ALL_ACCESS, &parent) == ERROR_SUCCESS) {
                RegDeleteKeyW(parent, HANDLER_VERB);
                RegCloseKey(parent);
            }
        }
        RegCloseKey(key);
    }
    if (status != ERROR_SUCCESS) {
        printf("error: HKLM\\%ls could not be removed (error %ld).\n", HANDLER_KEY, status);
        return 1;
    }
    printf("removed: HKLM\\%ls.\n", HANDLER_KEY);
    return 0;
}

static int run(int argc, WCHAR **argv)
{
    if (argc >= 3 && wcscmp(argv[1], L"folder-handler") && !wcsncmp(argv[argc - 1], L"--before=", 9)) {
        const WCHAR *value = argv[argc - 1] + 9;
        WCHAR *end;
        ULARGE_INTEGER cutoff;
        errno = 0;
        cutoff.QuadPart = wcstoull(value, &end, 10);
        if (*value < L'0' || *value > L'9' || errno == ERANGE || *end || !cutoff.QuadPart)
            return 2;
        process_cutoff.dwLowDateTime = cutoff.LowPart;
        process_cutoff.dwHighDateTime = cutoff.HighPart;
        argc--;
    }
    if ((argc == 2 || (argc == 3 && !wcscmp(argv[2], L"--borderless"))) && !wcscmp(argv[1], L"hide-tray")) {
        if (!process_cutoff.dwLowDateTime && !process_cutoff.dwHighDateTime)
            GetSystemTimeAsFileTime(&process_cutoff);
        int result = set_tray_hidden(1);
        if (argc == 3)
            remove_window_frame();
        return result;
    }
    if (argc == 2 && !wcscmp(argv[1], L"window-margin")) {
        struct search s;
        if (find(&s, L"Chrome_WidgetWin_1", 1) != 1)
            return 1;
        report_margin(s.found[0]);
        return 0;
    }
    if (argc == 2 && !wcscmp(argv[1], L"show-tray"))
        return set_tray_hidden(0);
    if (argc == 2 && !wcscmp(argv[1], L"close-window"))
        return close_window();
    if (argc == 2 && !wcscmp(argv[1], L"end-session"))
        return end_session();
    if (argc == 3 && !wcscmp(argv[1], L"folder-handler")
        && (!wcscmp(argv[2], L"status") || !wcscmp(argv[2], L"set") || !wcscmp(argv[2], L"remove")))
        return folder_handler(argv[2]);
    printf("usage: questlog_ctl.exe (hide-tray [--borderless] | window-margin"
           " | show-tray | close-window | end-session) [--before=FILETIME]\n"
           "       questlog_ctl.exe folder-handler status|set|remove\n");
    return 2;
}

/* Entry point (built with -nostdlib): arguments come from the command line. */
void start(void)
{
    int argc;
    WCHAR **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    int code = run(argc, argv);
    fflush(stdout);
    ExitProcess(code);
}
