// SPDX-License-Identifier: MIT
#pragma once
#include <windows.h>
#include <cstdint>
#include <cstddef>

// Stable public COM identity; must match mfcam.py. Never change on an update.
inline constexpr GUID CLSID_MirrorLabCamera =
    {0x6fbb7f42, 0x72e7, 0x4b31, {0x9d, 0x63, 0xff, 0x39, 0xd2, 0x37, 0xa1, 0x28}};
inline constexpr wchar_t CameraClsid[] = L"{6FBB7F42-72E7-4B31-9D63-FF39D237A128}";
inline constexpr wchar_t CameraName[] = L"MirrorLab Camera (experimental)";
inline constexpr wchar_t MappingName[] = L"Global\\MirrorLab.Camera.v1";
inline constexpr wchar_t LockName[] = L"Global\\MirrorLab.Camera.v1.Lock";
inline constexpr wchar_t ProducerName[] = L"Global\\MirrorLab.Camera.v1.Producer";
struct alignas(8) FrameHeader {
    char magic[4];
    uint32_t version, headerSize, width, height, fps, format, stride;
    uint64_t sequence, heartbeat;
    uint8_t reserved[16];
};
static_assert(sizeof(FrameHeader) == 64);
static_assert(offsetof(FrameHeader, sequence) == 32);
static_assert(offsetof(FrameHeader, heartbeat) == 40);
inline constexpr size_t MappingSize = sizeof(FrameHeader) + 1920 * 1080 * 4;
