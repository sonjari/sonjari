using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public static class GateWin
{
    public sealed class Window
    {
        public IntPtr Handle { get; set; }
        public int Pid { get; set; }
        public string Title { get; set; }
        public string ClassName { get; set; }
    }

    private delegate bool EnumCallback(IntPtr hwnd, IntPtr argument);
    [DllImport("user32.dll")] private static extern bool EnumWindows(EnumCallback callback, IntPtr argument);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr hwnd, out int pid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowText(IntPtr hwnd, StringBuilder text, int max);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetClassName(IntPtr hwnd, StringBuilder text, int max);
    [DllImport("user32.dll")] private static extern bool PostMessage(IntPtr hwnd, uint message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] private static extern bool ShowWindowAsync(IntPtr hwnd, int command);
    [DllImport("user32.dll")] private static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] private static extern void mouse_event(uint flags, uint x, uint y, uint data, UIntPtr extra);

    public static Window[] VisibleWindows()
    {
        var windows = new List<Window>();
        EnumWindows(delegate(IntPtr hwnd, IntPtr unused) {
            if (IsWindowVisible(hwnd) && !IsIconic(hwnd))
            {
                int pid;
                var title = new StringBuilder(512);
                var windowClass = new StringBuilder(256);
                GetWindowThreadProcessId(hwnd, out pid);
                GetWindowText(hwnd, title, title.Capacity);
                GetClassName(hwnd, windowClass, windowClass.Capacity);
                windows.Add(new Window { Handle = hwnd, Pid = pid, Title = title.ToString(), ClassName = windowClass.ToString() });
            }
            return true;
        }, IntPtr.Zero);
        return windows.ToArray();
    }

    public static bool Close(IntPtr hwnd) { return PostMessage(hwnd, 0x0010, IntPtr.Zero, IntPtr.Zero); }
    public static bool Hide(IntPtr hwnd) { return ShowWindowAsync(hwnd, 0); }

    public static bool Click(int x, int y, bool right)
    {
        if (!SetCursorPos(x, y)) return false;
        mouse_event(right ? 8u : 2u, 0, 0, 0, UIntPtr.Zero);
        mouse_event(right ? 16u : 4u, 0, 0, 0, UIntPtr.Zero);
        return true;
    }

    [ComImport, Guid("2e941141-7f97-4756-ba1d-9decde894a3d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IActivation
    {
        [PreserveSig] int ActivateApplication(
            [MarshalAs(UnmanagedType.LPWStr)] string app,
            [MarshalAs(UnmanagedType.LPWStr)] string args, uint options, out uint pid);
    }

    public static uint Launch(string app)
    {
        var manager = (IActivation)Activator.CreateInstance(Type.GetTypeFromCLSID(
            new Guid("45BA127D-10A8-46EA-8AB7-56EA9078943C")));
        try
        {
            uint pid;
            Marshal.ThrowExceptionForHR(manager.ActivateApplication(app, null, 0, out pid));
            return pid;
        }
        finally { Marshal.ReleaseComObject(manager); }
    }
}
