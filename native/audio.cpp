// One owning MTA worker. Never use the system default device.
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <audioclientactivationparams.h>
#include <cfgmgr32.h>
#include <wrl.h>
#include <initguid.h>
#include <devpkey.h>
#include <functiondiscoverykeys_devpkey.h>
#include <ks.h>
#include <ksmedia.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <memory>
using namespace Microsoft::WRL;
#define API extern "C" __declspec(dllexport)
#define CHECK(expr) do { HRESULT hr_ = (expr); if (FAILED(hr_)) return hr_; } while(false)

struct Activation final : RuntimeClass<RuntimeClassFlags<ClassicCom>,
                                      IActivateAudioInterfaceCompletionHandler, FtmBase> {
    HANDLE done = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    HRESULT status = E_PENDING;
    ComPtr<IUnknown> object;
    ~Activation() { if (done) CloseHandle(done); }
    HRESULT STDMETHODCALLTYPE ActivateCompleted(IActivateAudioInterfaceAsyncOperation* op) override {
        HRESULT inner = E_FAIL;
        HRESULT hr = op->GetActivateResult(&inner, &object);
        status = FAILED(hr) ? hr : inner;
        SetEvent(done);
        return S_OK;
    }
};

struct Session {
    static constexpr unsigned RING_SAMPLES = 11520; // 120 ms interleaved stereo (5760 frames)
    ComPtr<IAudioClient> capture, render;
    ComPtr<IAudioCaptureClient> input;
    ComPtr<IAudioRenderClient> output;
    UINT32 size = 0;
    bool floating = false, started = false, primed = false;
    std::array<short, RING_SAMPLES> ring{};
    unsigned head = 0, used = 0, over = 0, under = 0, starved = 0;
};

API Session* pp_open() {
    if (FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) return nullptr;
    auto s = new(std::nothrow) Session;
    if (!s) CoUninitialize();
    return s;
}
API void pp_stop_render(Session* s) {
    if (s->render) { s->render->Stop(); s->render->Reset(); }
    s->output.Reset();
    s->render.Reset();
    s->started = false;
}
API void pp_stop_capture(Session* s) {
    if (s->capture) s->capture->Stop();
    s->input.Reset();
    s->capture.Reset();
    s->used = s->head = 0;
    s->primed = false;
}
API void pp_close(Session* s) {
    pp_stop_render(s);
    pp_stop_capture(s);
    delete s;
    CoUninitialize();
}

API HRESULT pp_capture(Session* s, DWORD pid) {
    pp_stop_capture(s);
    if (!pid) return E_INVALIDARG;
    AUDIOCLIENT_ACTIVATION_PARAMS params{};
    params.ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK;
    params.ProcessLoopbackParams.TargetProcessId = pid;
    params.ProcessLoopbackParams.ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE;
    PROPVARIANT pv{};
    pv.vt = VT_BLOB;
    pv.blob = {sizeof(params), reinterpret_cast<BYTE*>(&params)};
    auto callback = Make<Activation>();
    if (!callback || !callback->done) return E_OUTOFMEMORY;
    ComPtr<IActivateAudioInterfaceAsyncOperation> op;
    CHECK(ActivateAudioInterfaceAsync(VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
        __uuidof(IAudioClient), &pv, callback.Get(), &op));
    if (WaitForSingleObject(callback->done, 1500) != WAIT_OBJECT_0)
        return HRESULT_FROM_WIN32(ERROR_TIMEOUT);
    CHECK(callback->status);
    CHECK(callback->object.As(&s->capture));
    WAVEFORMATEX fmt{WAVE_FORMAT_PCM, 2, 48000, 192000, 4, 16, 0};
    CHECK(s->capture->Initialize(AUDCLNT_SHAREMODE_SHARED,
        AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM |
        AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY, 0, 0, &fmt, nullptr));
    CHECK(s->capture->GetService(IID_PPV_ARGS(&s->input)));
    return s->capture->Start();
}

API HRESULT pp_read(Session* s, short* dst, unsigned* stats) {
    if (!s->input) return E_UNEXPECTED;
    for (int packet = 0; packet < 32; ++packet) {
        UINT32 count = 0;
        CHECK(s->input->GetNextPacketSize(&count));
        if (!count) break;
        BYTE* data = nullptr;
        DWORD flags = 0;
        CHECK(s->input->GetBuffer(&data, &count, &flags, nullptr, nullptr));
        auto pcm = reinterpret_cast<const short*>(data);
        if (s->used + count * 2 > s->ring.size()) ++s->over;
        for (unsigned i = 0; i < count * 2; ++i) {
            if (s->used == s->ring.size()) {
                s->head = (s->head + 1) % s->ring.size();
                --s->used;
            }
            s->ring[(s->head + s->used++) % s->ring.size()] =
                (!pcm || (flags & AUDCLNT_BUFFERFLAGS_SILENT)) ? 0 : pcm[i];
        }
        CHECK(s->input->ReleaseBuffer(count));
    }
    const unsigned n = std::min(s->used, 960u);
    for (unsigned i = 0; i < n; ++i) dst[i] = s->ring[(s->head + i) % s->ring.size()];
    std::fill(dst + n, dst + 960, 0);
    s->used -= n;
    s->head = (s->head + n) % s->ring.size();
    if (n == 960) s->primed = true;
    else if (s->primed) ++s->under;
    stats[0] = s->used / 2;
    stats[1] = s->under;
    stats[2] = s->over;
    stats[3] = n / 2;
    stats[4] = s->starved;
    return S_OK;
}

static HRESULT endpoint(const wchar_t* path, IMMDevice** target) {
    wchar_t instance[MAX_DEVICE_ID_LEN]{};
    ULONG bytes = sizeof(instance);
    DEVPROPTYPE type{};
    if (CM_Get_Device_Interface_PropertyW(path, &DEVPKEY_Device_InstanceId, &type,
        reinterpret_cast<BYTE*>(instance), &bytes, 0) != CR_SUCCESS || type != DEVPROP_TYPE_STRING)
        return HRESULT_FROM_WIN32(ERROR_NOT_FOUND);
    DEVINST node{};
    GUID id{};
    bytes = sizeof(id);
    if (CM_Locate_DevNodeW(&node, instance, CM_LOCATE_DEVNODE_NORMAL) != CR_SUCCESS ||
        CM_Get_DevNode_PropertyW(node, &DEVPKEY_Device_ContainerId, &type,
        reinterpret_cast<BYTE*>(&id), &bytes, 0) != CR_SUCCESS ||
        type != DEVPROP_TYPE_GUID || id == GUID_NULL) return E_ACCESSDENIED;
    ComPtr<IMMDeviceEnumerator> enumerator;
    CHECK(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_INPROC_SERVER,
                           IID_PPV_ARGS(&enumerator)));
    ComPtr<IMMDeviceCollection> list;
    CHECK(enumerator->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, &list));
    UINT count = 0;
    CHECK(list->GetCount(&count));
    ComPtr<IMMDevice> match;
    for (UINT i = 0; i < count; ++i) {
        ComPtr<IMMDevice> device;
        ComPtr<IPropertyStore> props;
        if (FAILED(list->Item(i, &device)) || FAILED(device->OpenPropertyStore(STGM_READ, &props))) continue;
        PROPVARIANT value{};
        const bool same = SUCCEEDED(props->GetValue(PKEY_Device_ContainerId, &value)) &&
            value.vt == VT_CLSID && value.puuid && *value.puuid == id;
        PropVariantClear(&value);
        if (same) {
            if (match) return HRESULT_FROM_WIN32(ERROR_DUP_NAME);
            match = device;
        }
    }
    if (!match) return HRESULT_FROM_WIN32(ERROR_DEVICE_NOT_CONNECTED);
    return match.CopyTo(target);
}

// Return the actual mix format even on an unsupported endpoint. Probe never starts it.
API HRESULT pp_endpoint(Session* s, const wchar_t* path, wchar_t* deviceId, unsigned* info, int start) {
    pp_stop_render(s);
    ComPtr<IMMDevice> device;
    CHECK(endpoint(path, &device));
    LPWSTR name = nullptr;
    CHECK(device->GetId(&name));
    auto copied = wcscpy_s(deviceId, 512, name);
    CoTaskMemFree(name);
    if (copied) return E_INVALIDARG;
    ComPtr<IAudioClient> client;
    CHECK(device->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, &client));
    WAVEFORMATEX* raw = nullptr;
    CHECK(client->GetMixFormat(&raw));
    std::unique_ptr<WAVEFORMATEX, decltype(&CoTaskMemFree)> format(raw, CoTaskMemFree);
    const bool ext = raw->wFormatTag == WAVE_FORMAT_EXTENSIBLE && raw->cbSize >= 22;
    auto ex = reinterpret_cast<WAVEFORMATEXTENSIBLE*>(raw);
    bool floating = ext ? ex->SubFormat == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT : raw->wFormatTag == WAVE_FORMAT_IEEE_FLOAT;
    bool pcm = ext ? ex->SubFormat == KSDATAFORMAT_SUBTYPE_PCM : raw->wFormatTag == WAVE_FORMAT_PCM;
    info[0] = raw->nSamplesPerSec;
    info[1] = raw->nChannels;
    info[2] = raw->wBitsPerSample;
    info[3] = ext ? ex->dwChannelMask : 0;
    info[4] = floating;
    if (info[0] != 48000 || info[1] != 4 ||
        (info[3] && info[3] != KSAUDIO_SPEAKER_QUAD && info[3] != 0x603) ||
        !((floating && info[2] == 32) || (pcm && info[2] == 16)) ||
        raw->nBlockAlign != info[2] / 2) return AUDCLNT_E_UNSUPPORTED_FORMAT;
    WAVEFORMATEX* closest = nullptr;
    HRESULT supported = client->IsFormatSupported(AUDCLNT_SHAREMODE_SHARED, raw, &closest);
    CoTaskMemFree(closest);
    if (supported != S_OK) return AUDCLNT_E_UNSUPPORTED_FORMAT;
    if (!start) return S_OK;
    CHECK(client->Initialize(AUDCLNT_SHAREMODE_SHARED, 0, 600000, 0, raw, nullptr));
    CHECK(client->GetBufferSize(&s->size));
    if (s->size < 480) return AUDCLNT_E_BUFFER_TOO_LARGE;
    CHECK(client->GetService(IID_PPV_ARGS(&s->output)));
    s->render = client;
    s->floating = floating;
    return S_OK;
}

API HRESULT pp_write(Session* s, const float* stereo) {
    if (!s->render || !s->output) return E_UNEXPECTED;
    UINT32 padding = 0;
    CHECK(s->render->GetCurrentPadding(&padding));
    if (s->started && !padding) ++s->starved;
    if (padding + 480 > s->size) return S_FALSE;
    BYTE* p = nullptr;
    // Keep two engine periods (20 ms) in reserve. Re-prime after a scheduling stall.
    if (!padding && s->size >= 1440) {
        CHECK(s->output->GetBuffer(960, &p));
        CHECK(s->output->ReleaseBuffer(960, AUDCLNT_BUFFERFLAGS_SILENT));
    } else if (!padding && s->size >= 960) {
        CHECK(s->output->GetBuffer(480, &p));
        CHECK(s->output->ReleaseBuffer(480, AUDCLNT_BUFFERFLAGS_SILENT));
    }
    CHECK(s->output->GetBuffer(480, &p));
    for (int i = 0; i < 480 * 4; ++i) {
        float v = (i % 4 < 2) ? 0 : stereo[(i / 4) * 2 + i % 4 - 2];
        v = std::isfinite(v) ? std::clamp(v, -.45f, .45f) : 0;
        if (s->floating) reinterpret_cast<float*>(p)[i] = v;
        else reinterpret_cast<short*>(p)[i] = static_cast<short>(v * 32767);
    }
    CHECK(s->output->ReleaseBuffer(480, 0));
    if (!s->started) {
        CHECK(s->render->Start());
        s->started = true;
    }
    return S_OK;
}
