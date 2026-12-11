// SPDX-License-Identifier: MIT
// Experimental Windows 11 virtual camera administration; no background helper.
#include "camera.h"
#include <mfapi.h>
#include <mfidl.h>
#include <mfvirtualcamera.h>
#include <wrl/client.h>
#include <iostream>
#include <cwchar>
#include <string>
#include <filesystem>
using Microsoft::WRL::ComPtr;

int wmain(int argc, wchar_t** argv) {
    if (argc != 2 || (wcscmp(argv[1], L"install") && wcscmp(argv[1], L"uninstall") &&
                      wcscmp(argv[1], L"status"))) {
        std::wcerr << L"Experimental MirrorLab Camera (Windows 11 22000+)\n"
                      L"Usage: mirrorlab-vcam.exe install|uninstall|status\n"
                      L"Install/uninstall require administrator rights.\n";
        return 2;
    }
    const std::wstring key = std::wstring(L"SOFTWARE\\Classes\\CLSID\\") + CameraClsid + L"\\InprocServer32";
    if (!wcscmp(argv[1], L"status")) {
        HKEY value{};
        auto err = RegOpenKeyExW(HKEY_LOCAL_MACHINE, key.c_str(), 0, KEY_READ | KEY_WOW64_64KEY, &value);
        if (!err) RegCloseKey(value);
        std::wcout << (err ? L"Experimental camera COM source is not installed.\n" :
                            L"Experimental camera COM source is registered; capture health is not verified.\n");
        return err ? 1 : 0;
    }
    auto hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (FAILED(hr)) return 1;
    hr = MFStartup(MF_VERSION);
    if (FAILED(hr)) { CoUninitialize(); return 1; }
    wchar_t exe[32768]{};
    GetModuleFileNameW(nullptr, exe, ARRAYSIZE(exe));
    auto dllPath = std::filesystem::path(exe).parent_path() / L"MirrorLabVCam.dll";
    auto dll = LoadLibraryExW(dllPath.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!dll) hr = HRESULT_FROM_WIN32(GetLastError());
    const bool install = !wcscmp(argv[1], L"install");
    using Register = HRESULT (STDAPICALLTYPE*)();
    Register reg = dll ? reinterpret_cast<Register>(GetProcAddress(dll, install ? "DllRegisterServer" : "DllUnregisterServer")) : nullptr;
    if (dll && !reg) hr = E_NOINTERFACE;
    // Register before activation; remove the camera before unregistering the source.
    if (SUCCEEDED(hr) && install) hr = reg();
    ComPtr<IMFVirtualCamera> camera;
    if (SUCCEEDED(hr)) hr = MFCreateVirtualCamera(MFVirtualCameraType_SoftwareCameraSource,
        MFVirtualCameraLifetime_System, MFVirtualCameraAccess_AllUsers, CameraName,
        CameraClsid, nullptr, 0, &camera);
    if (SUCCEEDED(hr)) hr = install ? camera->Start(nullptr) : camera->Remove();
    if (SUCCEEDED(hr) && !install) hr = reg();
    if (camera) camera->Shutdown();
    camera.Reset();
    if (dll) FreeLibrary(dll);
    MFShutdown();
    CoUninitialize();
    if (FAILED(hr)) {
        std::wcerr << L"Experimental camera operation failed: HRESULT 0x" << std::hex << hr
                   << L". Use Windows 11 22000+, run as administrator, and enable camera privacy access.\n";
        return 1;
    }
    std::wcout << L"Experimental MirrorLab Camera " << (install ? L"installed" : L"uninstalled") << L".\n";
    return 0;
}
