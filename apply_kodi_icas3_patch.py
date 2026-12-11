#!/usr/bin/env python3
"""Patch Kodi (xbmc/xbmc) 21.3-Omega for VW ICAS3:
1. tools/android/packaging/xbmc/src/Main.java.in:
   - Dynamic WindowInsets left padding on R.id.VideoLayout (avoids 195px CarNavigationBar
     without shrinking 700px height) and exports KODI_ICAS3_LEFT_INSET env var.
   - Auto-wake ICAS3 JoystickService in onCreate() via ServiceManager("joystick_service")
     Binder transact(1, "jsEventStart") / transact(5) and JoystickManager reflection fallback,
     so gamepad works without launching MAME4droid first.
2. xbmc/platform/android/activity/AndroidTouch.cpp:
   - Subtracts KODI_ICAS3_LEFT_INSET from AMotionEvent_getX so touch aligns with UI.
3. xbmc/platform/android/peripherals/AndroidJoystickState.{h,cpp} & PeripheralBusAndroid.cpp:
   - Adds InitializeVirtual(int deviceId) fallback for injected deviceId=1 (GetInputDevice == null).
"""

from pathlib import Path
import re
import sys


def replace_exact_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"[{label}] 匹配次数异常: {count}（期望 1）")
    print(f"[OK] {label}")
    return text.replace(old, new, 1)


def replace_regex_once(text: str, pattern: str, replacement, label: str, flags: int = 0) -> str:
    matches = list(re.finditer(pattern, text, flags))
    if len(matches) != 1:
        raise RuntimeError(f"[{label}] 正则匹配次数异常: {len(matches)}（期望 1）")
    print(f"[OK] {label}")
    return re.sub(pattern, replacement, text, count=1, flags=flags)


ICAS3_WAKEUP_METHOD = """  private void activateIcas3Gamepad() {
    // 1. Direct Binder call to RsiService's "joystick_service" (registered via ServiceManager.addService)
    try {
      Class<?> smClass = Class.forName("android.os.ServiceManager");
      java.lang.reflect.Method getService = smClass.getMethod("getService", String.class);
      android.os.IBinder binder = (android.os.IBinder) getService.invoke(null, "joystick_service");
      if (binder != null) {
        final String descriptor = "com.cns.android.joystick.IJoystickService";
        // Try TRANSACTION_JoystickKeyState = 1 with "jsEventStart"
        android.os.Parcel data = android.os.Parcel.obtain();
        android.os.Parcel reply = android.os.Parcel.obtain();
        try {
          data.writeInterfaceToken(descriptor);
          data.writeString("jsEventStart");
          binder.transact(1, data, reply, 0);
          reply.readException();
          Log.i(TAG, "ICAS3 joystick_service activated via transact(1, jsEventStart)");
          return;
        } catch (Throwable t1) {
          Log.w(TAG, "ICAS3 transact(1) failed, trying transact(5): " + t1.getMessage());
        } finally {
          data.recycle();
          reply.recycle();
        }

        // Fallback: Try TRANSACTION_onStartListener = 5 (no args)
        android.os.Parcel data5 = android.os.Parcel.obtain();
        android.os.Parcel reply5 = android.os.Parcel.obtain();
        try {
          data5.writeInterfaceToken(descriptor);
          binder.transact(5, data5, reply5, 0);
          reply5.readException();
          Log.i(TAG, "ICAS3 joystick_service activated via transact(5)");
          return;
        } catch (Throwable t5) {
          Log.w(TAG, "ICAS3 transact(5) failed: " + t5.getMessage());
        } finally {
          data5.recycle();
          reply5.recycle();
        }
      }
    } catch (Throwable ignored) {
      // Non-ICAS3 device or ServiceManager restricted
    }

    // 2. Fallback: Reflect com.cns.android.joystick.JoystickManager
    try {
      Class<?> jmClass = Class.forName("com.cns.android.joystick.JoystickManager");
      Object jm = null;
      try {
        jm = jmClass.getMethod("getInstance").invoke(null);
      } catch (NoSuchMethodException e) {
        jm = jmClass.getMethod("getInstance", android.content.Context.class).invoke(null, getApplicationContext());
      }
      if (jm != null) {
        try {
          jmClass.getMethod("startListening").invoke(jm);
          Log.i(TAG, "ICAS3 JoystickManager.startListening() invoked");
        } catch (NoSuchMethodException e) {
          jmClass.getMethod("onStartListener").invoke(jm);
          Log.i(TAG, "ICAS3 JoystickManager.onStartListener() invoked");
        }
      }
    } catch (Throwable ignored) {
      // Safe no-op on non-ICAS3 devices
    }
  }

"""

ICAS3_WAKEUP_CALL = """    new Thread(new Runnable() {
      @Override
      public void run() {
        activateIcas3Gamepad();
      }
    }, "icas3-gamepad-init").start();"""


def patch_main_java(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    if "KODI_ICAS3_LEFT_INSET" not in text:
        text = replace_exact_once(
            text,
            "import android.os.Bundle;",
            "import android.os.Bundle;\nimport android.system.Os;",
            "Main.java.in: 导入 android.system.Os",
        )

        insets_setup = """    mVideoLayout = (RelativeLayout) findViewById(R.id.VideoLayout);
    mVideoLayout.setBackgroundColor(Color.BLACK);
    mDecorView.setOnApplyWindowInsetsListener(new View.OnApplyWindowInsetsListener() {
      @Override
      public WindowInsets onApplyWindowInsets(View v, WindowInsets insets) {
        int leftInset = 0;
        if (Build.VERSION.SDK_INT >= 30) {
          leftInset = insets.getInsetsIgnoringVisibility(WindowInsets.Type.systemBars()).left;
        } else {
          leftInset = Math.max(insets.getSystemWindowInsetLeft(), insets.getStableInsetLeft());
        }
        if (mVideoLayout != null && mVideoLayout.getPaddingLeft() != leftInset) {
          mVideoLayout.setPadding(leftInset, 0, 0, 0);
          try {
            Os.setenv("KODI_ICAS3_LEFT_INSET", String.valueOf(leftInset), true);
          } catch (Exception e) {
            Log.w(TAG, "Failed to set KODI_ICAS3_LEFT_INSET", e);
          }
          Log.i(TAG, "ICAS3 leftInset applied: " + leftInset);
        }
        return v.onApplyWindowInsets(insets);
      }
    });"""

        text = replace_exact_once(
            text,
            "    mVideoLayout = (RelativeLayout) findViewById(R.id.VideoLayout);",
            insets_setup,
            "Main.java.in: 添加动态左侧 WindowInsets 避让",
        )
    else:
        print("[SKIP] Main.java.in: WindowInsets 避让已存在")

    if "activateIcas3Gamepad()" not in text:
        text = replace_regex_once(
            text,
            r"(^[ \t]*(?:@Override\s*\r?\n[ \t]*)?(?:public|protected)\s+void\s+onCreate\s*\(\s*Bundle\s+\w+\s*\))",
            lambda m: ICAS3_WAKEUP_METHOD + m.group(1),
            "Main.java.in: 添加 activateIcas3Gamepad 方法",
            flags=re.MULTILINE,
        )
        text = replace_exact_once(
            text,
            "super.onCreate(savedInstanceState);",
            "super.onCreate(savedInstanceState);\n" + ICAS3_WAKEUP_CALL,
            "Main.java.in: 在 onCreate 中调用 activateIcas3Gamepad",
        )
    else:
        print("[SKIP] Main.java.in: 已包含 activateIcas3Gamepad()")

    path.write_text(text, encoding="utf-8")


def patch_android_touch(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    if "KODI_ICAS3_LEFT_INSET" in text:
        print("[SKIP] AndroidTouch.cpp 已打过补丁，跳过")
        return

    text = replace_exact_once(
        text,
        '#include "AndroidTouch.h"',
        '#include "AndroidTouch.h"\n\n#include <algorithm>\n#include <cstdlib>',
        "AndroidTouch.cpp: 添加 <algorithm> 与 <cstdlib>",
    )

    coords_pattern = (
        r"float x = AMotionEvent_getX\(event, touchPointer\);\s*"
        r"float y = AMotionEvent_getY\(event, touchPointer\);\s*"
        r"int64_t time = AMotionEvent_getEventTime\(event\);\s*"
        r"// first update all touch pointers\s*"
        r"for \(unsigned int pointer = 0; pointer < numPointers; pointer\+\+\)\s*"
        r"CGenericTouchInputHandler::GetInstance\(\)\.UpdateTouchPointer\(pointer,\s*AMotionEvent_getX\(event,\s*pointer\),\s*AMotionEvent_getY\(event,\s*pointer\),\s*AMotionEvent_getEventTime\(event\)\);"
    )

    new_coords = """float leftOffset = 0.0f;
  if (const char* envLeft = std::getenv("KODI_ICAS3_LEFT_INSET"))
    leftOffset = static_cast<float>(std::atoi(envLeft));

  float x = std::max(0.0f, AMotionEvent_getX(event, touchPointer) - leftOffset);
  float y = AMotionEvent_getY(event, touchPointer);
  int64_t time = AMotionEvent_getEventTime(event);

  // first update all touch pointers
  for (unsigned int pointer = 0; pointer < numPointers; pointer++)
  {
    float px = std::max(0.0f, AMotionEvent_getX(event, pointer) - leftOffset);
    CGenericTouchInputHandler::GetInstance().UpdateTouchPointer(pointer, px, AMotionEvent_getY(event, pointer),
                                                                AMotionEvent_getEventTime(event));
  }"""

    text = replace_regex_once(
        text,
        coords_pattern,
        lambda m: new_coords,
        "AndroidTouch.cpp: 扣减 KODI_ICAS3_LEFT_INSET 触摸 X 偏移",
        flags=re.DOTALL,
    )

    path.write_text(text, encoding="utf-8")


def patch_joystick_state_h(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    if "InitializeVirtual(" in text:
        print("[SKIP] AndroidJoystickState.h 已打过补丁，跳过")
        return

    text = replace_exact_once(
        text,
        "  bool Initialize(const CJNIViewInputDevice& inputDevice);",
        "  bool Initialize(const CJNIViewInputDevice& inputDevice);\n  bool InitializeVirtual(int deviceId);",
        "AndroidJoystickState.h: 声明 InitializeVirtual",
    )

    path.write_text(text, encoding="utf-8")


def patch_joystick_state_cpp(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    if "CAndroidJoystickState::InitializeVirtual" in text:
        print("[SKIP] AndroidJoystickState.cpp 已打过补丁，跳过")
        return

    virtual_impl = """bool CAndroidJoystickState::InitializeVirtual(int deviceId)
{
  m_deviceId = deviceId;
  m_axes.clear();
  m_buttons.clear();

  for (int axisId : AxisIDs)
  {
    if (ContainsAxis(axisId, m_axes))
      continue;

    JoystickAxis axis{{axisId}, 0.05f, 0.0f, -1.0f, 1.0f, 2.0f, 0.0f};
    MapAxisIds(axisId, AMOTION_EVENT_AXIS_LTRIGGER, AMOTION_EVENT_AXIS_BRAKE, axis.ids);
    MapAxisIds(axisId, AMOTION_EVENT_AXIS_RTRIGGER, AMOTION_EVENT_AXIS_GAS, axis.ids);
    m_axes.emplace_back(std::move(axis));
  }

  for (int buttonKeycode : ButtonKeycodes)
    m_buttons.emplace_back(JoystickAxis{{buttonKeycode}});

  m_analogState.assign(GetAxisCount(), 0.0f);
  CLog::Log(LOGINFO, "CAndroidJoystickState: initialized virtual device ID {} ({} buttons, {} axes)",
            m_deviceId, GetButtonCount(), GetAxisCount());
  return true;
}

bool CAndroidJoystickState::Initialize(const CJNIViewInputDevice& inputDevice)"""

    text = replace_exact_once(
        text,
        "bool CAndroidJoystickState::Initialize(const CJNIViewInputDevice& inputDevice)",
        virtual_impl,
        "AndroidJoystickState.cpp: 实现 InitializeVirtual",
    )

    path.write_text(text, encoding="utf-8")


def patch_peripheral_bus_android(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    if "InitializeVirtual(deviceId)" in text:
        print("[SKIP] PeripheralBusAndroid.cpp 已打过补丁，跳过")
        return

    # 1. Allow InitializeProperties to continue when CXBMCApp::GetInputDevice(deviceId) is null
    device_guard_pattern = (
        r"const CJNIViewInputDevice device = CXBMCApp::GetInputDevice\(deviceId\);\s*"
        r"if \(!device\)\s*\{\s*"
        r"CLog::Log\(LOGWARNING,\s*\"CPeripheralBusAndroid: failed to get input device with ID \{\}\",\s*deviceId\);\s*"
        r"return false;\s*\}\s*"
        r"CPeripheralJoystick& joystick = static_cast<CPeripheralJoystick&>\(peripheral\);\s*"
        r"if \(device\.getControllerNumber\(\) > 0\)"
    )
    device_guard_replacement = """const CJNIViewInputDevice device = CXBMCApp::GetInputDevice(deviceId);
  if (!device)
    CLog::Log(LOGINFO, "CPeripheralBusAndroid: using virtual input device fallback for ID {}", deviceId);

  CPeripheralJoystick& joystick = static_cast<CPeripheralJoystick&>(peripheral);
  if (device && device.getControllerNumber() > 0)"""

    text = replace_regex_once(
        text,
        device_guard_pattern,
        lambda m: device_guard_replacement,
        "PeripheralBusAndroid.cpp: InitializeProperties 允许空 InputDevice",
        flags=re.DOTALL,
    )

    # 2. Fall back to InitializeVirtual when InputDevice == null
    old_init = """  // prepare the joystick state
  CAndroidJoystickState state;
  if (!state.Initialize(device))
  {"""
    new_init = """  // prepare the joystick state
  CAndroidJoystickState state;
  bool initialized = device ? state.Initialize(device) : state.InitializeVirtual(deviceId);
  if (!initialized)
  {"""
    text = replace_exact_once(
        text,
        old_init,
        new_init,
        "PeripheralBusAndroid.cpp: InitializeProperties 支持虚拟设备回退",
    )

    # 3. Lazily register virtual device in OnInputDeviceEvent when deviceId is missing & GetInputDevice is null
    old_event = """  // find the matching joystick state
  auto joystickState = m_joystickStates.find(deviceId);
  if (joystickState == m_joystickStates.end())
  {
    CLog::Log(LOGDEBUG,
              "CPeripheralBusAndroid: ignoring input event for non-joystick device with ID {}",
              deviceId);
    return false;
  }"""
    new_event = """  // find the matching joystick state
  auto joystickState = m_joystickStates.find(deviceId);
  if (joystickState == m_joystickStates.end())
  {
    if (deviceId >= 0 && !CXBMCApp::GetInputDevice(deviceId))
    {
      CAndroidJoystickState virtualState;
      if (virtualState.InitializeVirtual(deviceId))
      {
        auto inserted = m_joystickStates.emplace(deviceId, std::move(virtualState));
        joystickState = inserted.first;

        PeripheralScanResult result;
        result.m_type = PERIPHERAL_JOYSTICK;
        result.m_strLocation = GetDeviceLocation(deviceId);
        result.m_strDeviceName = "VW ICAS3 Virtual Gamepad";
        result.m_mappedBusType = PERIPHERAL_BUS_ANDROID;
        {
          std::unique_lock<CCriticalSection> resLock(m_critSectionResults);
          m_scanResults.m_results.emplace_back(result);
        }
        OnDeviceAdded(result.m_strLocation);
      }
    }
  }
  if (joystickState == m_joystickStates.end())
  {
    CLog::Log(LOGDEBUG,
              "CPeripheralBusAndroid: ignoring input event for non-joystick device with ID {}",
              deviceId);
    return false;
  }"""

    text = replace_exact_once(
        text,
        old_event,
        new_event,
        "PeripheralBusAndroid.cpp: OnInputDeviceEvent 自动注册虚拟手柄",
    )

    path.write_text(text, encoding="utf-8")


def main() -> int:
    root = Path.cwd()
    main_java = root / "tools/android/packaging/xbmc/src/Main.java.in"
    android_touch = root / "xbmc/platform/android/activity/AndroidTouch.cpp"
    joy_h = root / "xbmc/platform/android/peripherals/AndroidJoystickState.h"
    joy_cpp = root / "xbmc/platform/android/peripherals/AndroidJoystickState.cpp"
    bus_cpp = root / "xbmc/platform/android/peripherals/PeripheralBusAndroid.cpp"

    required = [main_java, android_touch, joy_h, joy_cpp, bus_cpp]
    missing = [str(p) for p in required if not p.is_file()]
    if missing:
        print("错误：请在 xbmc 仓库根目录（21.3-Omega）下运行本脚本。缺少文件：\n" + "\n".join(missing), file=sys.stderr)
        return 1

    patch_main_java(main_java)
    patch_android_touch(android_touch)
    patch_joystick_state_h(joy_h)
    patch_joystick_state_cpp(joy_cpp)
    patch_peripheral_bus_android(bus_cpp)
    print("全部 Kodi 21.3-Omega ICAS3 补丁已应用完成。可执行 git diff 检查改动。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
