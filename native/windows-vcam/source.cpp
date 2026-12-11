// SPDX-License-Identifier: MIT
// Experimental CPU-only Media Foundation source. No third-party source is vendored.
#include "camera.h"
#include <mfapi.h>
#include <mfidl.h>
#include <mferror.h>
#include <mfvirtualcamera.h>
#include <sddl.h>
// Instantiate the KS GUIDs here: ksguid.lib is not shipped by current Windows SDKs.
#include <initguid.h>
#include <ks.h>
#include <ksmedia.h>
#include <ksproxy.h>
#include <wrl.h>
#include <atomic>
#include <algorithm>
#include <array>
#include <chrono>
#include <condition_variable>
#include <cstring>
#include <deque>
#include <mutex>
#include <thread>
#include <vector>
#include <string>
using namespace Microsoft::WRL;
#define CHECK(call) do { const HRESULT result_ = (call); if (FAILED(result_)) return result_; } while (0)
static HMODULE moduleHandle{};
static std::atomic<long> objects{0}, serverLocks{0};
struct Lifetime { Lifetime() { ++objects; } ~Lifetime() { --objects; } };

class Transport {
    HANDLE mapping_{}, lock_{}, producer_{};
    BYTE* view_{};
public:
    ~Transport() {
        if (view_) UnmapViewOfFile(view_);
        if (mapping_) CloseHandle(mapping_);
        if (lock_) CloseHandle(lock_);
        if (producer_) CloseHandle(producer_);
    }
    HRESULT Open() {
        // LocalService has SeCreateGlobalPrivilege; an ordinary app does not.
        // Authenticated users may feed frames, but never receive executable rights.
        PSECURITY_DESCRIPTOR sd{};
        if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
            L"D:P(A;;GA;;;SY)(A;;GA;;;LS)(A;;GRGW;;;AU)S:(ML;;NW;;;ME)",
            SDDL_REVISION_1, &sd, nullptr)) return HRESULT_FROM_WIN32(GetLastError());
        SECURITY_ATTRIBUTES sa{sizeof(sa), sd, FALSE};
        lock_ = CreateMutexW(&sa, FALSE, LockName);
        producer_ = CreateMutexW(&sa, FALSE, ProducerName);
        mapping_ = CreateFileMappingW(INVALID_HANDLE_VALUE, &sa, PAGE_READWRITE, 0,
                                     static_cast<DWORD>(MappingSize), MappingName);
        const auto error = GetLastError();
        LocalFree(sd);
        if (!lock_ || !producer_ || !mapping_) return HRESULT_FROM_WIN32(error ? error : ERROR_ACCESS_DENIED);
        view_ = static_cast<BYTE*>(MapViewOfFile(mapping_, FILE_MAP_ALL_ACCESS, 0, 0, MappingSize));
        if (!view_) return HRESULT_FROM_WIN32(GetLastError());
        auto wait = WaitForSingleObject(lock_, 1000);
        if (wait != WAIT_OBJECT_0 && wait != WAIT_ABANDONED) return E_FAIL;
        auto* h = reinterpret_cast<FrameHeader*>(view_);
        // Only initialize empty storage, not a producer's existing frame.
        if (std::memcmp(h->magic, "MLVC", 4) || h->version != 1 || h->headerSize != 64) {
            *h = {};
            std::memcpy(h->magic, "MLVC", 4);
            h->version = 1; h->headerSize = 64; h->fps = 30; h->format = 1;
        }
        ReleaseMutex(lock_);
        return S_OK;
    }
    bool Read(std::vector<BYTE>& result, UINT32 width, UINT32 height) {
        if (!view_) return false;
        auto wait = WaitForSingleObject(lock_, 5);
        if (wait != WAIT_OBJECT_0 && wait != WAIT_ABANDONED) return false;
        FrameHeader h{};
        std::memcpy(&h, view_, sizeof(h));
        const auto now = GetTickCount64();
        bool valid = !std::memcmp(h.magic, "MLVC", 4) && h.version == 1 && h.headerSize == 64 &&
            h.format == 1 && h.width > 0 && h.width <= 1920 && h.height > 0 && h.height <= 1080 &&
            h.stride == h.width * 4 && h.fps > 0 && h.fps <= 240 &&
            h.sequence != 0 && !(h.sequence & 1) && h.heartbeat && now >= h.heartbeat && now - h.heartbeat < 2000;
        if (valid) {
            // Copy/resize while holding the cross-process mutex: safe even on ARM64.
            const BYTE* src = view_ + 64;
            for (UINT32 y = 0; y < height; ++y)
                for (UINT32 x = 0; x < width; ++x)
                    std::memcpy(result.data() + (y * width + x) * 4,
                        src + ((y * h.height / height) * h.stride) + (x * h.width / width) * 4, 4);
            valid = reinterpret_cast<FrameHeader*>(view_)->sequence == h.sequence;
        }
        ReleaseMutex(lock_);
        return valid;
    }
};

static void Placeholder(std::vector<BYTE>& frame, UINT32 width, UINT32 height) {
    // GDI draws into a top-down DIB; works without an interactive desktop.
    BITMAPINFO info{};
    info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    info.bmiHeader.biWidth = width;
    info.bmiHeader.biHeight = -static_cast<LONG>(height);
    info.bmiHeader.biPlanes = 1; info.bmiHeader.biBitCount = 32; info.bmiHeader.biCompression = BI_RGB;
    void* pixels{};
    HDC dc = CreateCompatibleDC(nullptr);
    if (!dc) return;
    HBITMAP bitmap = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &pixels, nullptr, 0);
    if (bitmap) {
        auto old = SelectObject(dc, bitmap);
        RECT rect{0, 0, static_cast<LONG>(width), static_cast<LONG>(height)};
        auto brush = CreateSolidBrush(RGB(18, 22, 30));
        FillRect(dc, &rect, brush); DeleteObject(brush);
        SetBkMode(dc, TRANSPARENT); SetTextColor(dc, RGB(210, 216, 228));
        auto font = CreateFontW(-static_cast<int>(height / 22), 0, 0, 0, FW_NORMAL, FALSE, FALSE,
            FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, DEFAULT_QUALITY,
            DEFAULT_PITCH, L"Segoe UI");
        auto oldFont = SelectObject(dc, font);
        DrawTextW(dc, L"MirrorLab \x2014 start the app\nExperimental Windows camera", -1, &rect,
                  DT_CENTER | DT_WORDBREAK | DT_NOPREFIX);
        GdiFlush();
        std::memcpy(frame.data(), pixels, frame.size());
        SelectObject(dc, oldFont); DeleteObject(font);
        SelectObject(dc, old); DeleteObject(bitmap);
    }
    DeleteDC(dc);
}

static HRESULT MakeType(UINT32 width, UINT32 height, REFGUID subtype, IMFMediaType** output) {
    ComPtr<IMFMediaType> type;
    CHECK(MFCreateMediaType(&type));
    CHECK(type->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video));
    CHECK(type->SetGUID(MF_MT_SUBTYPE, subtype));
    CHECK(MFSetAttributeSize(type.Get(), MF_MT_FRAME_SIZE, width, height));
    CHECK(MFSetAttributeRatio(type.Get(), MF_MT_FRAME_RATE, 30, 1));
    CHECK(MFSetAttributeRatio(type.Get(), MF_MT_PIXEL_ASPECT_RATIO, 1, 1));
    CHECK(type->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive));
    CHECK(type->SetUINT32(MF_MT_ALL_SAMPLES_INDEPENDENT, TRUE));
    CHECK(type->SetUINT32(MF_MT_FIXED_SIZE_SAMPLES, TRUE));
    CHECK(type->SetUINT32(MF_MT_SAMPLE_SIZE, width * height * (subtype == MFVideoFormat_NV12 ? 3 : 8) / 2));
    // Both payloads are top-down; RGB32 rows advance by width * 4 bytes.
    CHECK(type->SetUINT32(MF_MT_DEFAULT_STRIDE, subtype == MFVideoFormat_NV12 ? width : width * 4));
    CHECK(type->SetUINT32(MF_MT_VIDEO_NOMINAL_RANGE, MFNominalRange_16_235));
    return type.CopyTo(output);
}

class Stream final : public RuntimeClass<RuntimeClassFlags<ClassicCom>, ChainInterfaces<IMFMediaStream2, IMFMediaStream, IMFMediaEventGenerator>, IKsControl>, private Lifetime {
    std::mutex mutex_;
    std::condition_variable cv_;
    std::thread worker_;
    bool shutdown_{false}, started_{false};
    MF_STREAM_STATE state_{MF_STREAM_STATE_STOPPED};
    std::deque<ComPtr<IUnknown>> requests_;
    ComPtr<IMFMediaSource> source_;
    ComPtr<IMFStreamDescriptor> descriptor_;
    ComPtr<IMFMediaEventQueue> events_;
    ComPtr<IMFMediaType> type_;
    Transport transport_;
    LONGLONG timestamp_{0};
    HRESULT Sample(IUnknown* token) {
        UINT32 width{}, height{};
        GUID format{};
        CHECK(MFGetAttributeSize(type_.Get(), MF_MT_FRAME_SIZE, &width, &height));
        CHECK(type_->GetGUID(MF_MT_SUBTYPE, &format));
        std::vector<BYTE> bgra(width * height * 4, 24);
        if (!transport_.Read(bgra, width, height)) Placeholder(bgra, width, height);
        const DWORD size = width * height * (format == MFVideoFormat_NV12 ? 3 : 8) / 2;
        ComPtr<IMFMediaBuffer> buffer;
        CHECK(MFCreateMemoryBuffer(size, &buffer));
        BYTE* bytes{};
        CHECK(buffer->Lock(&bytes, nullptr, nullptr));
        if (format == MFVideoFormat_RGB32) {
            std::memcpy(bytes, bgra.data(), size);
        } else {
            auto clamp = [](int v) { return static_cast<BYTE>(std::clamp(v, 0, 255)); };
            for (UINT32 y = 0; y < height; ++y) {
                for (UINT32 x = 0; x < width; ++x) {
                    const BYTE* p = bgra.data() + (y * width + x) * 4;
                    bytes[y * width + x] = clamp(((66 * p[2] + 129 * p[1] + 25 * p[0] + 128) >> 8) + 16);
                }
            }
            for (UINT32 y = 0; y < height; y += 2) {
                for (UINT32 x = 0; x < width; x += 2) {
                    int r=0, g=0, b=0;
                    for (UINT32 dy=0; dy<2; ++dy) for (UINT32 dx=0; dx<2; ++dx) {
                        const BYTE* p = bgra.data() + ((y+dy)*width+x+dx)*4;
                        b+=p[0]; g+=p[1]; r+=p[2];
                    }
                    r/=4; g/=4; b/=4;
                    const auto uv = width * height + (y/2)*width+x;
                    bytes[uv] = clamp(((-38*r-74*g+112*b+128)>>8)+128);
                    bytes[uv+1] = clamp(((112*r-94*g-18*b+128)>>8)+128);
                }
            }
        }
        buffer->Unlock();
        CHECK(buffer->SetCurrentLength(size));
        ComPtr<IMFSample> sample;
        CHECK(MFCreateSample(&sample));
        CHECK(sample->AddBuffer(buffer.Get()));
        CHECK(sample->SetSampleTime(timestamp_));
        CHECK(sample->SetSampleDuration(10'000'000 / 30));
        timestamp_ += 10'000'000 / 30;
        if (token) CHECK(sample->SetUnknown(MFSampleExtension_Token, token));
        return events_->QueueEventParamUnk(MEMediaSample, GUID_NULL, S_OK, sample.Get());
    }
    void Run() {
        std::unique_lock<std::mutex> guard(mutex_);
        auto next = std::chrono::steady_clock::now();
        while (!shutdown_) {
            cv_.wait(guard, [&] { return shutdown_ || (started_ && !requests_.empty()); });
            if (shutdown_) break;
            if (cv_.wait_until(guard, next, [&] { return shutdown_ || !started_; })) continue;
            auto token = requests_.front(); requests_.pop_front();
            // Serialized with Stop/Shutdown; a request never emits after MEStreamStopped.
            HRESULT hr = E_FAIL;
            try { hr = Sample(token.Get()); } catch (...) { hr = E_OUTOFMEMORY; }
            if (FAILED(hr)) events_->QueueEventParamVar(MEError, GUID_NULL, hr, nullptr);
            next = std::max(next + std::chrono::microseconds(33333), std::chrono::steady_clock::now());
        }
    }
public:
    HRESULT Initialize(IMFMediaSource* source, IMFStreamDescriptor* descriptor) {
        source_ = source; descriptor_ = descriptor;
        CHECK(MFCreateEventQueue(&events_));
        CHECK(transport_.Open());
        try { worker_ = std::thread([this] { Run(); }); } catch (...) { return E_OUTOFMEMORY; }
        return S_OK;
    }
    ~Stream() { Shutdown(); }
    void Shutdown() {
        {
            std::lock_guard<std::mutex> guard(mutex_);
            shutdown_ = true; started_ = false; state_ = MF_STREAM_STATE_STOPPED; requests_.clear();
            if (events_) events_->Shutdown();
            source_.Reset();
        }
        cv_.notify_all();
        if (worker_.joinable()) worker_.join();
    }
    HRESULT Start(IMFMediaType* type) {
        std::lock_guard<std::mutex> guard(mutex_);
        if (shutdown_) return MF_E_SHUTDOWN;
        // Do not retain a caller-mutable media type. Validate and canonicalize.
        UINT32 width{}, height{}, numerator{}, denominator{};
        GUID subtype{};
        CHECK(MFGetAttributeSize(type, MF_MT_FRAME_SIZE, &width, &height));
        CHECK(MFGetAttributeRatio(type, MF_MT_FRAME_RATE, &numerator, &denominator));
        CHECK(type->GetGUID(MF_MT_SUBTYPE, &subtype));
        if (!((width == 1280 && height == 720) || (width == 640 && height == 480)) ||
            numerator != 30 || denominator != 1 ||
            (subtype != MFVideoFormat_NV12 && subtype != MFVideoFormat_RGB32)) return MF_E_INVALIDMEDIATYPE;
        type_.Reset();
        CHECK(MakeType(width, height, subtype, &type_));
        started_ = true; state_ = MF_STREAM_STATE_RUNNING; timestamp_ = 0;
        PROPVARIANT value{}; value.vt = VT_I8; value.hVal.QuadPart = 0;
        CHECK(events_->QueueEventParamVar(MEStreamStarted, GUID_NULL, S_OK, &value));
        cv_.notify_all(); return S_OK;
    }
    HRESULT Stop() {
        std::lock_guard<std::mutex> guard(mutex_);
        if (shutdown_) return MF_E_SHUTDOWN;
        started_ = false; state_ = MF_STREAM_STATE_STOPPED; requests_.clear(); cv_.notify_all();
        return events_->QueueEventParamVar(MEStreamStopped, GUID_NULL, S_OK, nullptr);
    }
    STDMETHODIMP GetEvent(DWORD flags, IMFMediaEvent** event) override { return events_->GetEvent(flags, event); }
    STDMETHODIMP BeginGetEvent(IMFAsyncCallback* cb, IUnknown* state) override { return events_->BeginGetEvent(cb, state); }
    STDMETHODIMP EndGetEvent(IMFAsyncResult* result, IMFMediaEvent** event) override { return events_->EndGetEvent(result, event); }
    STDMETHODIMP QueueEvent(MediaEventType type, REFGUID guid, HRESULT status, const PROPVARIANT* value) override { return events_->QueueEventParamVar(type, guid, status, value); }
    STDMETHODIMP GetMediaSource(IMFMediaSource** source) override {
        std::lock_guard<std::mutex> guard(mutex_);
        return shutdown_ ? MF_E_SHUTDOWN : source_.CopyTo(source);
    }
    STDMETHODIMP GetStreamDescriptor(IMFStreamDescriptor** descriptor) override { return descriptor_.CopyTo(descriptor); }

    STDMETHODIMP SetStreamState(MF_STREAM_STATE state) override {
        std::lock_guard<std::mutex> guard(mutex_);
        if (shutdown_) return MF_E_SHUTDOWN;
        if (state == state_) return S_OK;
        switch (state) {
        case MF_STREAM_STATE_RUNNING:
            // Source::Start establishes the canonical type before streaming.
            if (!type_) return MF_E_INVALID_STATE_TRANSITION;
            started_ = true;
            break;
        case MF_STREAM_STATE_PAUSED:
            if (state_ != MF_STREAM_STATE_RUNNING) return MF_E_INVALID_STATE_TRANSITION;
            started_ = false;
            break;
        case MF_STREAM_STATE_STOPPED:
            started_ = false;
            requests_.clear();
            break;
        default:
            return MF_E_INVALID_STATE_TRANSITION;
        }
        state_ = state;
        cv_.notify_all();
        return S_OK;
    }
    STDMETHODIMP GetStreamState(MF_STREAM_STATE* state) override {
        if (!state) return E_POINTER;
        std::lock_guard<std::mutex> guard(mutex_);
        if (shutdown_) return MF_E_SHUTDOWN;
        *state = state_;
        return S_OK;
    }

    // Unsupported camera controls follow the VCamSample contract.
    STDMETHODIMP KsProperty(PKSPROPERTY property, ULONG, LPVOID, ULONG, ULONG* returned) override {
        if (!returned) return E_POINTER;
        *returned = 0;
        if (!property) return E_POINTER;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    STDMETHODIMP KsMethod(PKSMETHOD method, ULONG, LPVOID, ULONG, ULONG* returned) override {
        if (!returned) return E_POINTER;
        *returned = 0;
        if (!method) return E_POINTER;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    STDMETHODIMP KsEvent(PKSEVENT, ULONG, LPVOID, ULONG, ULONG* returned) override {
        if (!returned) return E_POINTER;
        *returned = 0;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    STDMETHODIMP RequestSample(IUnknown* token) override {
        std::lock_guard<std::mutex> guard(mutex_);
        if (shutdown_) return MF_E_SHUTDOWN;
        if (!started_) return MF_E_MEDIA_SOURCE_WRONGSTATE;
        if (requests_.size() >= 4) return MF_E_NOTACCEPTING;
        requests_.emplace_back(token); cv_.notify_all(); return S_OK;
    }
};

class Source final : public RuntimeClass<RuntimeClassFlags<ClassicCom>, ChainInterfaces<IMFMediaSourceEx, IMFMediaSource, IMFMediaEventGenerator>, IMFGetService, IKsControl, IMFSampleAllocatorControl>, private Lifetime {
    std::mutex mutex_;
    bool shutdown_{false}, announced_{false};
    ComPtr<IMFMediaEventQueue> events_;
    ComPtr<IMFPresentationDescriptor> presentation_;
    ComPtr<IMFStreamDescriptor> descriptor_;
    ComPtr<IMFAttributes> attributes_, streamAttributes_;
    ComPtr<Stream> stream_;
public:
    HRESULT Initialize() {
        CHECK(MFCreateEventQueue(&events_));
        CHECK(MFCreateAttributes(&attributes_, 4));
        CHECK(attributes_->SetGUID(MFT_TRANSFORM_CLSID_Attribute, CLSID_MirrorLabCamera));
        // Only the legacy <=30 fps profile matches our advertised formats.
        ComPtr<IMFSensorProfileCollection> profiles;
        ComPtr<IMFSensorProfile> profile;
        CHECK(MFCreateSensorProfileCollection(&profiles));
        CHECK(MFCreateSensorProfile(KSCAMERAPROFILE_Legacy, 0, nullptr, &profile));
        CHECK(profile->AddProfileFilter(0, L"((RES==;FRT<=30,1;SUT==))"));
        CHECK(profiles->AddProfile(profile.Get()));
        CHECK(attributes_->SetUnknown(MF_DEVICEMFT_SENSORPROFILE_COLLECTION, profiles.Get()));
        CHECK(attributes_->SetGUID(MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE, MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_GUID));
        CHECK(attributes_->SetUINT32(MF_VIRTUALCAMERA_PROVIDE_ASSOCIATED_CAMERA_SOURCES, FALSE));
        CHECK(MFCreateAttributes(&streamAttributes_, 4));
        CHECK(streamAttributes_->SetGUID(MF_DEVICESTREAM_STREAM_CATEGORY, PINNAME_VIDEO_CAPTURE));
        CHECK(streamAttributes_->SetUINT32(MF_DEVICESTREAM_STREAM_ID, 0));
        CHECK(streamAttributes_->SetUINT32(MF_DEVICESTREAM_ATTRIBUTE_FRAMESOURCE_TYPES, MFFrameSourceTypes_Color));
        CHECK(streamAttributes_->SetUINT32(MF_DEVICESTREAM_FRAMESERVER_SHARED, TRUE));
        std::array<ComPtr<IMFMediaType>, 4> types;
        CHECK(MakeType(1280, 720, MFVideoFormat_NV12, &types[0]));
        CHECK(MakeType(1280, 720, MFVideoFormat_RGB32, &types[1]));
        CHECK(MakeType(640, 480, MFVideoFormat_NV12, &types[2]));
        CHECK(MakeType(640, 480, MFVideoFormat_RGB32, &types[3]));
        IMFMediaType* raw[] = {types[0].Get(), types[1].Get(), types[2].Get(), types[3].Get()};
        CHECK(MFCreateStreamDescriptor(0, 4, raw, &descriptor_));
        ComPtr<IMFMediaTypeHandler> handler;
        CHECK(descriptor_->GetMediaTypeHandler(&handler));
        CHECK(handler->SetCurrentMediaType(types[0].Get()));
        IMFStreamDescriptor* desc[] = {descriptor_.Get()};
        CHECK(MFCreatePresentationDescriptor(1, desc, &presentation_));
        CHECK(presentation_->SelectStream(0));
        stream_ = Make<Stream>();
        if (!stream_) return E_OUTOFMEMORY;
        const auto hr = stream_->Initialize(this, descriptor_.Get());
        if (FAILED(hr)) { stream_->Shutdown(); stream_.Reset(); }
        return hr;
    }
    STDMETHODIMP GetEvent(DWORD flags, IMFMediaEvent** event) override { return events_->GetEvent(flags, event); }
    STDMETHODIMP BeginGetEvent(IMFAsyncCallback* cb, IUnknown* state) override { return events_->BeginGetEvent(cb, state); }
    STDMETHODIMP EndGetEvent(IMFAsyncResult* result, IMFMediaEvent** event) override { return events_->EndGetEvent(result, event); }
    STDMETHODIMP QueueEvent(MediaEventType type, REFGUID guid, HRESULT status, const PROPVARIANT* value) override { return events_->QueueEventParamVar(type, guid, status, value); }
    STDMETHODIMP GetCharacteristics(DWORD* flags) override {
        if (!flags) return E_POINTER;
        std::lock_guard<std::mutex> guard(mutex_);
        if (shutdown_) return MF_E_SHUTDOWN;
        *flags = MFMEDIASOURCE_IS_LIVE; return S_OK;
    }
    STDMETHODIMP CreatePresentationDescriptor(IMFPresentationDescriptor** desc) override {
        std::lock_guard<std::mutex> guard(mutex_);
        return shutdown_ ? MF_E_SHUTDOWN : presentation_->Clone(desc);
    }
    STDMETHODIMP Start(IMFPresentationDescriptor* pd, const GUID* format, const PROPVARIANT* position) override {
        if (!pd || !position) return E_POINTER;
        if (format && *format != GUID_NULL) return MF_E_UNSUPPORTED_TIME_FORMAT;
        if (position->vt != VT_EMPTY && (position->vt != VT_I8 || position->hVal.QuadPart != 0)) return MF_E_INVALIDREQUEST;
        std::lock_guard<std::mutex> guard(mutex_);
        if (shutdown_) return MF_E_SHUTDOWN;
        DWORD count{}; CHECK(pd->GetStreamDescriptorCount(&count));
        if (count != 1) return MF_E_INVALIDREQUEST;
        BOOL selected{}; ComPtr<IMFStreamDescriptor> desc;
        CHECK(pd->GetStreamDescriptorByIndex(0, &selected, &desc));
        if (!selected) return MF_E_INVALIDREQUEST;
        DWORD id{}; CHECK(desc->GetStreamIdentifier(&id));
        if (id != 0) return MF_E_INVALIDSTREAMNUMBER;
        ComPtr<IMFMediaTypeHandler> handler, own;
        ComPtr<IMFMediaType> type;
        CHECK(desc->GetMediaTypeHandler(&handler)); CHECK(handler->GetCurrentMediaType(&type));
        CHECK(descriptor_->GetMediaTypeHandler(&own)); CHECK(own->IsMediaTypeSupported(type.Get(), nullptr));
        CHECK(own->SetCurrentMediaType(type.Get()));
        CHECK(events_->QueueEventParamUnk(announced_ ? MEUpdatedStream : MENewStream, GUID_NULL, S_OK, static_cast<IMFMediaStream*>(stream_.Get())));
        announced_ = true;
        CHECK(stream_->Start(type.Get()));
        PROPVARIANT value{}; value.vt = VT_I8; value.hVal.QuadPart = 0;
        return events_->QueueEventParamVar(MESourceStarted, GUID_NULL, S_OK, &value);
    }
    STDMETHODIMP Stop() override {
        std::lock_guard<std::mutex> guard(mutex_);
        if (shutdown_) return MF_E_SHUTDOWN;
        CHECK(stream_->Stop());
        return events_->QueueEventParamVar(MESourceStopped, GUID_NULL, S_OK, nullptr);
    }
    STDMETHODIMP Pause() override { return MF_E_INVALID_STATE_TRANSITION; }
    STDMETHODIMP Shutdown() override {
        std::lock_guard<std::mutex> guard(mutex_);
        if (shutdown_) return MF_E_SHUTDOWN;
        shutdown_ = true;
        if (stream_) { stream_->Shutdown(); stream_.Reset(); }
        if (events_) events_->Shutdown();
        return S_OK;
    }
    STDMETHODIMP GetSourceAttributes(IMFAttributes** attrs) override { return attributes_.CopyTo(attrs); }
    STDMETHODIMP GetStreamAttributes(DWORD id, IMFAttributes** attrs) override { return id ? MF_E_INVALIDSTREAMNUMBER : streamAttributes_.CopyTo(attrs); }

    STDMETHODIMP SetD3DManager(IUnknown*) override {
        // No DXGI allocation path: do not claim to accept a manager we cannot use.
        return E_NOTIMPL;
    }
    STDMETHODIMP GetService(REFGUID, REFIID, void** object) override {
        if (!object) return E_POINTER;
        *object = nullptr;
        return MF_E_UNSUPPORTED_SERVICE;
    }
    STDMETHODIMP SetDefaultAllocator(DWORD id, IUnknown* allocator) override {
        std::lock_guard<std::mutex> guard(mutex_);
        if (shutdown_) return MF_E_SHUTDOWN;
        if (id != 0) return MF_E_INVALIDSTREAMNUMBER;
        if (!allocator) return E_POINTER;
        // UsesCustomAllocator: samples are allocated by our CPU memory path.
        return E_NOTIMPL;
    }
    STDMETHODIMP GetAllocatorUsage(DWORD id, DWORD* input, MFSampleAllocatorUsage* usage) override {
        if (!input || !usage) return E_POINTER;
        std::lock_guard<std::mutex> guard(mutex_);
        if (shutdown_) return MF_E_SHUTDOWN;
        if (id != 0) return MF_E_INVALIDSTREAMNUMBER;
        *input = 0;
        *usage = MFSampleAllocatorUsage_UsesCustomAllocator;
        return S_OK;
    }

    // Unsupported camera controls follow the VCamSample contract.
    STDMETHODIMP KsProperty(PKSPROPERTY property, ULONG, LPVOID, ULONG, ULONG* returned) override {
        if (!returned) return E_POINTER;
        *returned = 0;
        if (!property) return E_POINTER;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    STDMETHODIMP KsMethod(PKSMETHOD method, ULONG, LPVOID, ULONG, ULONG* returned) override {
        if (!returned) return E_POINTER;
        *returned = 0;
        if (!method) return E_POINTER;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    STDMETHODIMP KsEvent(PKSEVENT, ULONG, LPVOID, ULONG, ULONG* returned) override {
        if (!returned) return E_POINTER;
        *returned = 0;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }

};

class Activate final : public RuntimeClass<RuntimeClassFlags<ClassicCom>, ChainInterfaces<IMFActivate, IMFAttributes>>, private Lifetime {
    std::mutex mutex_;
    ComPtr<IMFAttributes> attrs_;
    ComPtr<Source> source_;
public:
    HRESULT Initialize() { return MFCreateAttributes(&attrs_, 4); }
    ~Activate() { ShutdownObject(); }
    STDMETHODIMP ActivateObject(REFIID iid, void** object) override {
        if (!object) return E_POINTER;
        *object = nullptr;
        std::lock_guard<std::mutex> guard(mutex_);
        if (!source_) {
            source_ = Make<Source>();
            if (!source_) return E_OUTOFMEMORY;
            HRESULT hr = source_->Initialize();
            if (FAILED(hr)) { source_->Shutdown(); source_.Reset(); return hr; }
        }
        return source_->QueryInterface(iid, object);
    }
    STDMETHODIMP ShutdownObject() override {
        std::lock_guard<std::mutex> guard(mutex_);
        if (source_) { source_->Shutdown(); source_.Reset(); }
        return S_OK;
    }
    STDMETHODIMP DetachObject() override {
        std::lock_guard<std::mutex> guard(mutex_);
        source_.Reset(); return S_OK;
    }
    STDMETHODIMP GetItem(REFGUID key, PROPVARIANT* value) override { return attrs_->GetItem(key, value); }
    STDMETHODIMP GetItemType(REFGUID key, MF_ATTRIBUTE_TYPE* type) override { return attrs_->GetItemType(key, type); }
    STDMETHODIMP CompareItem(REFGUID key, REFPROPVARIANT value, BOOL* result) override { return attrs_->CompareItem(key, value, result); }
    STDMETHODIMP Compare(IMFAttributes* theirs, MF_ATTRIBUTES_MATCH_TYPE match, BOOL* result) override { return attrs_->Compare(theirs, match, result); }
    STDMETHODIMP GetUINT32(REFGUID key, UINT32* value) override { return attrs_->GetUINT32(key, value); }
    STDMETHODIMP GetUINT64(REFGUID key, UINT64* value) override { return attrs_->GetUINT64(key, value); }
    STDMETHODIMP GetDouble(REFGUID key, double* value) override { return attrs_->GetDouble(key, value); }
    STDMETHODIMP GetGUID(REFGUID key, GUID* value) override { return attrs_->GetGUID(key, value); }
    STDMETHODIMP GetStringLength(REFGUID key, UINT32* length) override { return attrs_->GetStringLength(key, length); }
    STDMETHODIMP GetString(REFGUID key, LPWSTR value, UINT32 size, UINT32* length) override { return attrs_->GetString(key, value, size, length); }
    STDMETHODIMP GetAllocatedString(REFGUID key, LPWSTR* value, UINT32* length) override { return attrs_->GetAllocatedString(key, value, length); }
    STDMETHODIMP GetBlobSize(REFGUID key, UINT32* size) override { return attrs_->GetBlobSize(key, size); }
    STDMETHODIMP GetBlob(REFGUID key, UINT8* buffer, UINT32 size, UINT32* length) override { return attrs_->GetBlob(key, buffer, size, length); }
    STDMETHODIMP GetAllocatedBlob(REFGUID key, UINT8** buffer, UINT32* size) override { return attrs_->GetAllocatedBlob(key, buffer, size); }
    STDMETHODIMP GetUnknown(REFGUID key, REFIID iid, LPVOID* value) override { return attrs_->GetUnknown(key, iid, value); }
    STDMETHODIMP SetItem(REFGUID key, REFPROPVARIANT value) override { return attrs_->SetItem(key, value); }
    STDMETHODIMP DeleteItem(REFGUID key) override { return attrs_->DeleteItem(key); }
    STDMETHODIMP DeleteAllItems() override { return attrs_->DeleteAllItems(); }
    STDMETHODIMP SetUINT32(REFGUID key, UINT32 value) override { return attrs_->SetUINT32(key, value); }
    STDMETHODIMP SetUINT64(REFGUID key, UINT64 value) override { return attrs_->SetUINT64(key, value); }
    STDMETHODIMP SetDouble(REFGUID key, double value) override { return attrs_->SetDouble(key, value); }
    STDMETHODIMP SetGUID(REFGUID key, REFGUID value) override { return attrs_->SetGUID(key, value); }
    STDMETHODIMP SetString(REFGUID key, LPCWSTR value) override { return attrs_->SetString(key, value); }
    STDMETHODIMP SetBlob(REFGUID key, const UINT8* buffer, UINT32 size) override { return attrs_->SetBlob(key, buffer, size); }
    STDMETHODIMP SetUnknown(REFGUID key, IUnknown* value) override { return attrs_->SetUnknown(key, value); }
    STDMETHODIMP LockStore() override { return attrs_->LockStore(); }
    STDMETHODIMP UnlockStore() override { return attrs_->UnlockStore(); }
    STDMETHODIMP GetCount(UINT32* count) override { return attrs_->GetCount(count); }
    STDMETHODIMP GetItemByIndex(UINT32 index, GUID* key, PROPVARIANT* value) override { return attrs_->GetItemByIndex(index, key, value); }
    STDMETHODIMP CopyAllItems(IMFAttributes* target) override { return attrs_->CopyAllItems(target); }
};

class Factory final : public RuntimeClass<RuntimeClassFlags<ClassicCom>, IClassFactory>, private Lifetime {
public:
    STDMETHODIMP CreateInstance(IUnknown* outer, REFIID iid, void** object) override {
        if (!object) return E_POINTER;
        *object = nullptr;
        if (outer) return CLASS_E_NOAGGREGATION;
        auto activate = Make<Activate>();
        if (!activate) return E_OUTOFMEMORY;
        CHECK(activate->Initialize());
        return activate->QueryInterface(iid, object);
    }
    STDMETHODIMP LockServer(BOOL lock) override { lock ? ++serverLocks : --serverLocks; return S_OK; }
};

extern "C" BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) { moduleHandle = instance; DisableThreadLibraryCalls(instance); }
    return TRUE;
}
extern "C" HRESULT __stdcall DllGetClassObject(REFCLSID clsid, REFIID iid, void** object) {
    if (!object) return E_POINTER;
    *object = nullptr;
    if (clsid != CLSID_MirrorLabCamera) return CLASS_E_CLASSNOTAVAILABLE;
    auto factory = Make<Factory>();
    return factory ? factory->QueryInterface(iid, object) : E_OUTOFMEMORY;
}
extern "C" HRESULT __stdcall DllCanUnloadNow() { return objects == 0 && serverLocks == 0 ? S_OK : S_FALSE; }
extern "C" HRESULT __stdcall DllRegisterServer() {
    wchar_t path[32768]{};
    if (!GetModuleFileNameW(moduleHandle, path, ARRAYSIZE(path))) return HRESULT_FROM_WIN32(GetLastError());
    const std::wstring key = std::wstring(L"SOFTWARE\\Classes\\CLSID\\") + CameraClsid + L"\\InprocServer32";
    HKEY reg{};
    auto error = RegCreateKeyExW(HKEY_LOCAL_MACHINE, key.c_str(), 0, nullptr, 0,
        KEY_WRITE | KEY_WOW64_64KEY, nullptr, &reg, nullptr);
    if (error) return HRESULT_FROM_WIN32(error);
    error = RegSetValueExW(reg, nullptr, 0, REG_SZ, reinterpret_cast<const BYTE*>(path),
                         static_cast<DWORD>((wcslen(path) + 1) * sizeof(wchar_t)));
    if (!error) {
        const wchar_t model[] = L"Both";
        error = RegSetValueExW(reg, L"ThreadingModel", 0, REG_SZ,
                              reinterpret_cast<const BYTE*>(model), sizeof(model));
    }
    RegCloseKey(reg);
    return HRESULT_FROM_WIN32(error);
}
extern "C" HRESULT __stdcall DllUnregisterServer() {
    HKEY classes{};
    auto error = RegOpenKeyExW(HKEY_LOCAL_MACHINE, L"SOFTWARE\\Classes\\CLSID", 0,
                               KEY_READ | KEY_WRITE | DELETE | KEY_WOW64_64KEY, &classes);
    if (error) return HRESULT_FROM_WIN32(error);
    error = RegDeleteTreeW(classes, CameraClsid);
    RegCloseKey(classes);
    return error == ERROR_FILE_NOT_FOUND ? S_OK : HRESULT_FROM_WIN32(error);
}
