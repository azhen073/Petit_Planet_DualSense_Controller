// PetitPad Non-Injective Native HUD Overlay & Window-Scoped Capture (Windows 11 / Win10)
//
// Strictly non-injective:
// - Separate top-level Win32 overlay window owned by PetitPad (no DLL injection, no DX hook, no game memory access).
// - Uses Direct3D 11 + Direct2D 1.1 + DirectWrite + DirectComposition for premultiplied per-pixel alpha at 60 FPS.
// - Applies SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) so screen capture never sees the HUD overlay.
// - Provides targeted client-area window capture (PrintWindow PW_RENDERFULLCONTENT with client BitBlt fallback).

#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif

#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <d2d1_1.h>
#include <dwrite.h>
#include <dcomp.h>
#include <wrl/client.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#ifndef WDA_EXCLUDEFROMCAPTURE
#define WDA_EXCLUDEFROMCAPTURE 0x00000011
#endif
#ifndef PW_CLIENTONLY
#define PW_CLIENTONLY 0x00000001
#endif
#ifndef PW_RENDERFULLCONTENT
#define PW_RENDERFULLCONTENT 0x00000002
#endif
#ifndef WS_EX_NOREDIRECTIONBITMAP
#define WS_EX_NOREDIRECTIONBITMAP 0x00200000L
#endif

using Microsoft::WRL::ComPtr;

namespace {

constexpr int kMaxItems = 48;
constexpr int kMaxCovers = 32;
constexpr float kPi = 3.14159265358979323846f;

// Button visual shapes (passed from Python)
enum ButtonKind : int32_t {
    BTN_CIRCLE = 0,
    BTN_PS_CROSS = 1,
    BTN_PS_CIRCLE = 2,
    BTN_PS_SQUARE = 3,
    BTN_PS_TRIANGLE = 4,
    BTN_XBOX_A = 5,
    BTN_XBOX_B = 6,
    BTN_XBOX_X = 7,
    BTN_XBOX_Y = 8,
    BTN_PILL = 9,
    BTN_TRIGGER_L = 10,
    BTN_TRIGGER_R = 11,
    BTN_DPAD_UP = 12,
    BTN_DPAD_DOWN = 13,
    BTN_DPAD_LEFT = 14,
    BTN_DPAD_RIGHT = 15,
    BTN_STICK = 16,
    BTN_STICK_PRESS = 17,
};

enum ThemeKind : int32_t {
    THEME_PLAYSTATION = 0,
    THEME_XBOX = 1,
    THEME_SWITCH = 2,
};

enum StyleKind : int32_t {
    STYLE_COLOR = 0,
    STYLE_MONO = 1,
    STYLE_LIGHT = 2,
    STYLE_DARK = 3,
};

enum CoverStrategy : int32_t {
    COVER_OPAQUE = 0,
    COVER_TRANSLUCENT = 1,
    COVER_ADJACENT = 2,
};

#pragma pack(push, 4)
struct HudItemDesc {
    uint32_t id_hash;
    float px_x;
    float px_y;
    float width;
    float height;
    int32_t button_count;
    int32_t btn0_kind;
    int32_t btn1_kind;
    wchar_t btn0_label[16];
    wchar_t btn1_label[16];
    wchar_t action_label[48];
    int32_t mode;         // 0=tap, 1=hold, 2=long, 3=repeat
    int32_t pressed;      // 0/1
    int32_t emphasized;   // 0/1
    float hold_progress;  // 0..1
    float opacity;        // 0..1
};

struct HudCoverDesc {
    uint32_t id_hash;
    float px_x;
    float px_y;
    float width;
    float height;
    int32_t strategy;     // 0=opaque, 1=translucent, 2=adjacent
    uint32_t bg_argb;     // sampled game background ARGB
    int32_t button_count;
    int32_t btn0_kind;
    int32_t btn1_kind;
    wchar_t btn0_label[16];
    wchar_t btn1_label[16];
    int32_t pressed;
    float hold_progress;
    float confidence;
};

struct HudFrameDesc {
    int32_t visible;
    int32_t edit_mode;
    int32_t x;
    int32_t y;
    int32_t width;
    int32_t height;
    float dpi_scale;
    float global_opacity;
    float ui_scale;
    int32_t theme;
    int32_t style;
    int32_t animate;
    int32_t scene_badge_visible;
    wchar_t scene_title[64];
    int32_t item_count;
    int32_t cover_count;
};

struct HudOverlayStats {
    double fps;
    double avg_frame_ms;
    uint64_t rendered_frames;
    uint64_t dropped_frames;
    uint64_t hwnd;
    int32_t active;
    int32_t visible;
    int32_t edit_mode;
    int32_t edit_exit_requested;
    int32_t wda_excluded;
    int32_t hardware_accel;
    int32_t last_error;
    float drag_dx;
    float drag_dy;
    wchar_t backend_name[64];
};
#pragma pack(pop)

struct AnimItemState {
    float x = 0.0f;
    float y = 0.0f;
    float alpha = 0.0f;
    float press_t = 0.0f;
    float hold_t = 0.0f;
    bool initialized = false;
};

D2D1_COLOR_F argb_to_colorf(uint32_t argb, float alpha_mul = 1.0f) {
    float a = ((argb >> 24) & 0xFF) / 255.0f * alpha_mul;
    float r = ((argb >> 16) & 0xFF) / 255.0f;
    float g = ((argb >> 8) & 0xFF) / 255.0f;
    float b = (argb & 0xFF) / 255.0f;
    return D2D1::ColorF(r, g, b, std::clamp(a, 0.0f, 1.0f));
}

float lerp_exp(float cur, float target, float speed, float dt) {
    float factor = 1.0f - std::exp(-speed * std::max(0.0f, dt));
    return cur + (target - cur) * factor;
}

struct Palette {
    D2D1_COLOR_F card_bg;
    D2D1_COLOR_F card_border;
    D2D1_COLOR_F card_pressed_bg;
    D2D1_COLOR_F card_pressed_border;
    D2D1_COLOR_F glyph_bg;
    D2D1_COLOR_F glyph_border;
    D2D1_COLOR_F text_primary;
    D2D1_COLOR_F text_muted;
    D2D1_COLOR_F accent;
    bool use_button_colors;
};

Palette make_palette(int32_t style) {
    if (style == STYLE_LIGHT) {
        return Palette{
            D2D1::ColorF(0.96f, 0.98f, 1.00f, 0.90f),
            D2D1::ColorF(0.16f, 0.44f, 0.88f, 0.34f),
            D2D1::ColorF(0.88f, 0.94f, 1.00f, 0.96f),
            D2D1::ColorF(0.17f, 0.51f, 1.00f, 0.95f),
            D2D1::ColorF(0.92f, 0.95f, 1.00f, 0.98f),
            D2D1::ColorF(0.16f, 0.44f, 0.88f, 0.85f),
            D2D1::ColorF(0.06f, 0.14f, 0.26f, 0.98f),
            D2D1::ColorF(0.26f, 0.36f, 0.52f, 0.90f),
            D2D1::ColorF(0.17f, 0.51f, 1.00f, 1.00f),
            true,
        };
    }
    if (style == STYLE_DARK) {
        return Palette{
            D2D1::ColorF(0.06f, 0.09f, 0.14f, 0.84f),
            D2D1::ColorF(0.85f, 0.91f, 1.00f, 0.22f),
            D2D1::ColorF(0.10f, 0.22f, 0.42f, 0.92f),
            D2D1::ColorF(0.30f, 0.62f, 1.00f, 0.96f),
            D2D1::ColorF(0.09f, 0.13f, 0.20f, 0.96f),
            D2D1::ColorF(0.90f, 0.95f, 1.00f, 0.82f),
            D2D1::ColorF(0.96f, 0.98f, 1.00f, 0.98f),
            D2D1::ColorF(0.72f, 0.80f, 0.92f, 0.88f),
            D2D1::ColorF(0.30f, 0.62f, 1.00f, 1.00f),
            true,
        };
    }
    // STYLE_COLOR or STYLE_MONO — soft game-friendly frosted slate-porcelain
    return Palette{
        D2D1::ColorF(0.10f, 0.14f, 0.21f, 0.78f),
        D2D1::ColorF(0.92f, 0.96f, 1.00f, 0.26f),
        D2D1::ColorF(0.14f, 0.28f, 0.50f, 0.90f),
        D2D1::ColorF(0.30f, 0.62f, 1.00f, 0.95f),
        D2D1::ColorF(0.14f, 0.19f, 0.28f, 0.95f),
        D2D1::ColorF(0.92f, 0.96f, 1.00f, 0.85f),
        D2D1::ColorF(0.97f, 0.98f, 1.00f, 0.98f),
        D2D1::ColorF(0.76f, 0.84f, 0.95f, 0.88f),
        D2D1::ColorF(0.30f, 0.62f, 1.00f, 1.00f),
        style != STYLE_MONO,
    };
}

class OverlayInstance {
public:
    OverlayInstance() {
        std::memset(&pending_frame_, 0, sizeof(pending_frame_));
        pending_frame_.dpi_scale = 1.0f;
        pending_frame_.global_opacity = 0.92f;
        pending_frame_.ui_scale = 1.0f;
        pending_frame_.animate = 1;
        pending_frame_.width = 640;
        pending_frame_.height = 360;
        wcscpy_s(backend_name_, L"Uninitialized");
    }

    ~OverlayInstance() {
        stop();
    }

    bool start() {
        if (running_.load()) return true;
        stop_requested_.store(false);
        init_done_ = false;
        init_ok_ = false;
        worker_ = std::thread(&OverlayInstance::thread_main, this);
        std::unique_lock<std::mutex> lk(init_mu_);
        init_cv_.wait(lk, [this]() { return init_done_; });
        return init_ok_;
    }

    void stop() {
        stop_requested_.store(true);
        HWND h = hwnd_.load();
        if (h) {
            PostMessageW(h, WM_CLOSE, 0, 0);
        }
        if (worker_.joinable()) {
            worker_.join();
        }
        running_.store(false);
    }

    void update_frame(const HudFrameDesc& desc, const HudItemDesc* items, const HudCoverDesc* covers) {
        std::lock_guard<std::mutex> lk(frame_mu_);
        pending_frame_ = desc;
        int n_items = std::clamp(desc.item_count, 0, kMaxItems);
        pending_items_.assign(items, items + n_items);
        int n_covers = std::clamp(desc.cover_count, 0, kMaxCovers);
        pending_covers_.assign(covers, covers + n_covers);
        frame_dirty_ = true;
    }

    void get_stats(HudOverlayStats* out) {
        if (!out) return;
        std::lock_guard<std::mutex> lk(stats_mu_);
        out->fps = fps_;
        out->avg_frame_ms = avg_frame_ms_;
        out->rendered_frames = rendered_frames_;
        out->dropped_frames = dropped_frames_;
        out->hwnd = reinterpret_cast<uint64_t>(hwnd_.load());
        out->active = running_.load() ? 1 : 0;
        out->visible = current_visible_.load() ? 1 : 0;
        out->edit_mode = current_edit_mode_.load() ? 1 : 0;
        // Read-only telemetry: never destructively consume pending edit events here so
        // workbench /api/hud/state polling cannot steal Esc exit or drag deltas from _sync_once.
        out->edit_exit_requested = edit_exit_requested_.load();
        out->wda_excluded = wda_excluded_.load() ? 1 : 0;
        out->hardware_accel = hardware_accel_.load() ? 1 : 0;
        out->last_error = last_error_.load();
        out->drag_dx = drag_dx_.load();
        out->drag_dy = drag_dy_.load();
        wcscpy_s(out->backend_name, backend_name_);
    }

    void consume_edit_events(int32_t* out_exit_requested, float* out_drag_dx, float* out_drag_dy) {
        if (out_exit_requested) {
            *out_exit_requested = edit_exit_requested_.exchange(0);
        }
        if (out_drag_dx) {
            *out_drag_dx = drag_dx_.exchange(0.0f);
        }
        if (out_drag_dy) {
            *out_drag_dy = drag_dy_.exchange(0.0f);
        }
    }

private:
    static LRESULT CALLBACK static_wnd_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
        OverlayInstance* self = nullptr;
        if (msg == WM_NCCREATE) {
            auto* cs = reinterpret_cast<CREATESTRUCTW*>(lp);
            self = reinterpret_cast<OverlayInstance*>(cs->lpCreateParams);
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(self));
        } else {
            self = reinterpret_cast<OverlayInstance*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        }
        return self ? self->wnd_proc(hwnd, msg, wp, lp) : DefWindowProcW(hwnd, msg, wp, lp);
    }

    LRESULT wnd_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
        switch (msg) {
            case WM_MOUSEACTIVATE:
                return MA_NOACTIVATE;
            case WM_NCHITTEST:
                return current_edit_mode_.load() ? HTCLIENT : HTTRANSPARENT;
            case WM_KEYDOWN:
                if (wp == VK_ESCAPE && current_edit_mode_.load()) {
                    exit_edit_mode_immediately(hwnd);
                    return 0;
                }
                break;
            case WM_LBUTTONDOWN:
                if (current_edit_mode_.load()) {
                    dragging_ = true;
                    drag_last_x_ = static_cast<int16_t>(LOWORD(lp));
                    drag_last_y_ = static_cast<int16_t>(HIWORD(lp));
                    SetCapture(hwnd);
                    return 0;
                }
                break;
            case WM_MOUSEMOVE:
                if (dragging_ && current_edit_mode_.load()) {
                    int x = static_cast<int16_t>(LOWORD(lp));
                    int y = static_cast<int16_t>(HIWORD(lp));
                    float dx = static_cast<float>(x - drag_last_x_);
                    float dy = static_cast<float>(y - drag_last_y_);
                    drag_last_x_ = x;
                    drag_last_y_ = y;
                    float prev_x = drag_dx_.load();
                    while (!drag_dx_.compare_exchange_weak(prev_x, prev_x + dx)) {}
                    float prev_y = drag_dy_.load();
                    while (!drag_dy_.compare_exchange_weak(prev_y, prev_y + dy)) {}
                    return 0;
                }
                break;
            case WM_LBUTTONUP:
                if (dragging_) {
                    dragging_ = false;
                    ReleaseCapture();
                    return 0;
                }
                break;
            case WM_CLOSE:
                DestroyWindow(hwnd);
                return 0;
            case WM_DESTROY:
                PostQuitMessage(0);
                return 0;
            default:
                break;
        }
        return DefWindowProcW(hwnd, msg, wp, lp);
    }

    void exit_edit_mode_immediately(HWND hwnd) {
        current_edit_mode_.store(false);
        edit_exit_requested_.store(1);
        dragging_ = false;
        ReleaseCapture();
        LONG_PTR ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
        SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE);
    }

    bool init_window() {
        HINSTANCE hinst = GetModuleHandleW(nullptr);
        wchar_t cls_name[64];
        swprintf_s(cls_name, L"PetitPadHudOverlay_%lu", GetCurrentThreadId());

        WNDCLASSEXW wc{};
        wc.cbSize = sizeof(wc);
        wc.lpfnWndProc = &OverlayInstance::static_wnd_proc;
        wc.hInstance = hinst;
        wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
        wc.lpszClassName = cls_name;
        if (!RegisterClassExW(&wc)) {
            last_error_.store(static_cast<int32_t>(GetLastError()));
            return false;
        }
        class_name_ = cls_name;

        DWORD ex_style = WS_EX_NOREDIRECTIONBITMAP | WS_EX_LAYERED | WS_EX_TRANSPARENT |
                         WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST;
        HWND hwnd = CreateWindowExW(
            ex_style, cls_name, L"PetitPad HUD Overlay", WS_POPUP,
            0, 0, 640, 360, nullptr, nullptr, hinst, this);
        if (!hwnd) {
            last_error_.store(static_cast<int32_t>(GetLastError()));
            return false;
        }
        hwnd_.store(hwnd);

        // Exclude our overlay from all screen captures to prevent self-capture recognition loops!
        if (SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)) {
            wda_excluded_.store(true);
        } else {
            wda_excluded_.store(false);
        }
        ShowWindow(hwnd, SW_HIDE);
        return true;
    }

    bool init_graphics(int width, int height) {
        HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        com_inited_ = SUCCEEDED(hr);

        UINT flags = D3D11_CREATE_DEVICE_BGRA_SUPPORT;
        D3D_FEATURE_LEVEL fl_out = D3D_FEATURE_LEVEL_11_0;
        hr = D3D11CreateDevice(
            nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, flags,
            nullptr, 0, D3D11_SDK_VERSION, &d3d_device_, &fl_out, &d3d_context_);
        if (SUCCEEDED(hr)) {
            hardware_accel_.store(true);
            std::lock_guard<std::mutex> lk(stats_mu_);
            wcscpy_s(backend_name_, L"D3D11+D2D1+DWrite+DComp (Hardware)");
        } else {
            hr = D3D11CreateDevice(
                nullptr, D3D_DRIVER_TYPE_WARP, nullptr, flags,
                nullptr, 0, D3D11_SDK_VERSION, &d3d_device_, &fl_out, &d3d_context_);
            if (FAILED(hr)) {
                last_error_.store(static_cast<int32_t>(hr));
                return false;
            }
            hardware_accel_.store(false);
            std::lock_guard<std::mutex> lk(stats_mu_);
            wcscpy_s(backend_name_, L"D3D11+D2D1+DWrite+DComp (WARP)");
        }

        ComPtr<IDXGIDevice> dxgi_device;
        hr = d3d_device_.As(&dxgi_device);
        if (FAILED(hr)) return false;

        D2D1_FACTORY_OPTIONS opts{};
        hr = D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, __uuidof(ID2D1Factory1), &opts, &d2d_factory_);
        if (FAILED(hr)) return false;

        hr = d2d_factory_->CreateDevice(dxgi_device.Get(), &d2d_device_);
        if (FAILED(hr)) return false;

        hr = d2d_device_->CreateDeviceContext(D2D1_DEVICE_CONTEXT_OPTIONS_NONE, &d2d_context_);
        if (FAILED(hr)) return false;

        hr = DWriteCreateFactory(
            DWRITE_FACTORY_TYPE_SHARED, __uuidof(IDWriteFactory),
            reinterpret_cast<IUnknown**>(dwrite_factory_.GetAddressOf()));
        if (FAILED(hr)) return false;

        hr = CreateDXGIFactory2(0, __uuidof(IDXGIFactory2), reinterpret_cast<void**>(dxgi_factory_.GetAddressOf()));
        if (FAILED(hr)) return false;

        DXGI_SWAP_CHAIN_DESC1 sc_desc{};
        sc_desc.Width = static_cast<UINT>(std::max(64, width));
        sc_desc.Height = static_cast<UINT>(std::max(64, height));
        sc_desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        sc_desc.SampleDesc.Count = 1;
        sc_desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
        sc_desc.BufferCount = 2;
        sc_desc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_SEQUENTIAL;
        sc_desc.AlphaMode = DXGI_ALPHA_MODE_PREMULTIPLIED;
        sc_desc.Scaling = DXGI_SCALING_STRETCH;

        hr = dxgi_factory_->CreateSwapChainForComposition(d3d_device_.Get(), &sc_desc, nullptr, &swap_chain_);
        if (FAILED(hr)) {
            last_error_.store(static_cast<int32_t>(hr));
            return false;
        }
        swap_w_ = static_cast<int>(sc_desc.Width);
        swap_h_ = static_cast<int>(sc_desc.Height);

        hr = DCompositionCreateDevice(dxgi_device.Get(), __uuidof(IDCompositionDevice),
                                      reinterpret_cast<void**>(dcomp_device_.GetAddressOf()));
        if (FAILED(hr)) {
            last_error_.store(static_cast<int32_t>(hr));
            return false;
        }
        hr = dcomp_device_->CreateTargetForHwnd(hwnd_.load(), TRUE, &dcomp_target_);
        if (FAILED(hr)) return false;
        hr = dcomp_device_->CreateVisual(&dcomp_visual_);
        if (FAILED(hr)) return false;
        hr = dcomp_visual_->SetContent(swap_chain_.Get());
        if (FAILED(hr)) return false;
        hr = dcomp_target_->SetRoot(dcomp_visual_.Get());
        if (FAILED(hr)) return false;
        hr = dcomp_device_->Commit();
        if (FAILED(hr)) return false;

        if (!bind_swap_chain_target()) return false;

        d2d_context_->CreateSolidColorBrush(D2D1::ColorF(1, 1, 1, 1), &brush_);
        D2D1_STROKE_STYLE_PROPERTIES stroke_props = D2D1::StrokeStyleProperties(
            D2D1_CAP_STYLE_ROUND, D2D1_CAP_STYLE_ROUND, D2D1_CAP_STYLE_ROUND,
            D2D1_LINE_JOIN_ROUND);
        d2d_factory_->CreateStrokeStyle(stroke_props, nullptr, 0, &round_stroke_);

        D2D1_STROKE_STYLE_PROPERTIES dash_props = D2D1::StrokeStyleProperties(
            D2D1_CAP_STYLE_ROUND, D2D1_CAP_STYLE_ROUND, D2D1_CAP_STYLE_ROUND,
            D2D1_LINE_JOIN_ROUND, 10.0f, D2D1_DASH_STYLE_DASH);
        d2d_factory_->CreateStrokeStyle(dash_props, nullptr, 0, &dash_stroke_);

        rebuild_text_formats(1.0f);
        return true;
    }

    bool bind_swap_chain_target() {
        ComPtr<IDXGISurface> surface;
        HRESULT hr = swap_chain_->GetBuffer(0, __uuidof(IDXGISurface), reinterpret_cast<void**>(surface.GetAddressOf()));
        if (FAILED(hr)) return false;

        D2D1_BITMAP_PROPERTIES1 bp = D2D1::BitmapProperties1(
            D2D1_BITMAP_OPTIONS_TARGET | D2D1_BITMAP_OPTIONS_CANNOT_DRAW,
            D2D1::PixelFormat(DXGI_FORMAT_B8G8R8A8_UNORM, D2D1_ALPHA_MODE_PREMULTIPLIED));
        target_bitmap_.Reset();
        hr = d2d_context_->CreateBitmapFromDxgiSurface(surface.Get(), &bp, &target_bitmap_);
        if (FAILED(hr)) return false;
        d2d_context_->SetTarget(target_bitmap_.Get());
        d2d_context_->SetDpi(96.0f, 96.0f);
        return true;
    }

    bool resize_swap_chain(int width, int height) {
        int tw = std::max(64, width);
        int th = std::max(64, height);
        if (tw == swap_w_ && th == swap_h_) return true;
        d2d_context_->SetTarget(nullptr);
        target_bitmap_.Reset();
        HRESULT hr = swap_chain_->ResizeBuffers(2, static_cast<UINT>(tw), static_cast<UINT>(th),
                                                DXGI_FORMAT_B8G8R8A8_UNORM, 0);
        if (FAILED(hr)) {
            last_error_.store(static_cast<int32_t>(hr));
            return false;
        }
        swap_w_ = tw;
        swap_h_ = th;
        bool ok = bind_swap_chain_target();
        if (ok && dcomp_device_) dcomp_device_->Commit();
        return ok;
    }

    void rebuild_text_formats(float scale) {
        if (!dwrite_factory_) return;
        float s = std::clamp(scale, 0.5f, 3.0f);
        if (std::fabs(s - text_scale_) < 0.04f && fmt_label_ && fmt_glyph_ && fmt_badge_) return;
        text_scale_ = s;
        fmt_label_.Reset();
        fmt_glyph_.Reset();
        fmt_badge_.Reset();

        dwrite_factory_->CreateTextFormat(
            L"Microsoft YaHei UI", nullptr, DWRITE_FONT_WEIGHT_SEMI_BOLD,
            DWRITE_FONT_STYLE_NORMAL, DWRITE_FONT_STRETCH_NORMAL,
            14.5f * s, L"zh-CN", &fmt_label_);
        if (fmt_label_) {
            fmt_label_->SetTextAlignment(DWRITE_TEXT_ALIGNMENT_LEADING);
            fmt_label_->SetParagraphAlignment(DWRITE_PARAGRAPH_ALIGNMENT_CENTER);
            fmt_label_->SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP);
        }

        dwrite_factory_->CreateTextFormat(
            L"Segoe UI", nullptr, DWRITE_FONT_WEIGHT_BOLD,
            DWRITE_FONT_STYLE_NORMAL, DWRITE_FONT_STRETCH_NORMAL,
            13.5f * s, L"en-US", &fmt_glyph_);
        if (fmt_glyph_) {
            fmt_glyph_->SetTextAlignment(DWRITE_TEXT_ALIGNMENT_CENTER);
            fmt_glyph_->SetParagraphAlignment(DWRITE_PARAGRAPH_ALIGNMENT_CENTER);
            fmt_glyph_->SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP);
        }

        dwrite_factory_->CreateTextFormat(
            L"Microsoft YaHei UI", nullptr, DWRITE_FONT_WEIGHT_BOLD,
            DWRITE_FONT_STYLE_NORMAL, DWRITE_FONT_STRETCH_NORMAL,
            12.0f * s, L"zh-CN", &fmt_badge_);
        if (fmt_badge_) {
            fmt_badge_->SetTextAlignment(DWRITE_TEXT_ALIGNMENT_CENTER);
            fmt_badge_->SetParagraphAlignment(DWRITE_PARAGRAPH_ALIGNMENT_CENTER);
            fmt_badge_->SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP);
        }
    }

    void draw_hold_ring(float cx, float cy, float radius, float progress, float alpha, const D2D1_COLOR_F& accent) {
        if (progress <= 0.01f || !d2d_factory_ || !brush_) return;
        float p = std::clamp(progress, 0.0f, 1.0f);
        // Subtle background ring
        brush_->SetColor(D2D1::ColorF(1.0f, 1.0f, 1.0f, 0.25f * alpha));
        d2d_context_->DrawEllipse(D2D1::Ellipse(D2D1::Point2F(cx, cy), radius, radius), brush_.Get(), 2.4f);

        ComPtr<ID2D1PathGeometry> geo;
        if (FAILED(d2d_factory_->CreatePathGeometry(&geo))) return;
        ComPtr<ID2D1GeometrySink> sink;
        if (FAILED(geo->Open(&sink))) return;

        float start_ang = -kPi * 0.5f;
        float sweep = p * 2.0f * kPi;
        if (sweep >= 1.995f * kPi) sweep = 1.995f * kPi;
        float end_ang = start_ang + sweep;
        D2D1_POINT_2F start_pt = D2D1::Point2F(cx + radius * std::cos(start_ang), cy + radius * std::sin(start_ang));
        D2D1_POINT_2F end_pt = D2D1::Point2F(cx + radius * std::cos(end_ang), cy + radius * std::sin(end_ang));

        sink->BeginFigure(start_pt, D2D1_FIGURE_BEGIN_HOLLOW);
        D2D1_ARC_SEGMENT arc{};
        arc.point = end_pt;
        arc.size = D2D1::SizeF(radius, radius);
        arc.rotationAngle = 0.0f;
        arc.sweepDirection = D2D1_SWEEP_DIRECTION_CLOCKWISE;
        arc.arcSize = (sweep > kPi) ? D2D1_ARC_SIZE_LARGE : D2D1_ARC_SIZE_SMALL;
        sink->AddArc(arc);
        sink->EndFigure(D2D1_FIGURE_END_OPEN);
        sink->Close();

        D2D1_COLOR_F col = accent;
        col.a *= alpha;
        brush_->SetColor(col);
        d2d_context_->DrawGeometry(geo.Get(), brush_.Get(), 3.2f, round_stroke_.Get());
    }

    float draw_button_glyph(
        float x, float cy, float size, int32_t kind, const wchar_t* label,
        const Palette& pal, float alpha, bool pressed, float hold_progress) {
        float w = size;
        bool wide = (kind == BTN_PILL || kind == BTN_TRIGGER_L || kind == BTN_TRIGGER_R);
        size_t lbl_len = label ? wcslen(label) : 0;
        if (wide) {
            w = std::max(size * 1.32f, size * (0.68f + 0.28f * static_cast<float>(std::min<size_t>(lbl_len, 7))));
        } else if (lbl_len >= 3) {
            w = size * 1.24f;
        }
        float cx = x + w * 0.5f;
        float r = size * 0.46f;

        D2D1_COLOR_F fill = pressed ? pal.card_pressed_bg : pal.glyph_bg;
        fill.a *= alpha;
        D2D1_COLOR_F stroke = pressed ? pal.card_pressed_border : pal.glyph_border;
        stroke.a *= alpha;

        // Per-button semantic accent colors (Xbox ABXY / DualShock)
        D2D1_COLOR_F fg = pal.text_primary;
        fg.a *= alpha;
        if (pal.use_button_colors) {
            switch (kind) {
                case BTN_XBOX_A: fg = D2D1::ColorF(0.30f, 0.85f, 0.39f, alpha); stroke = fg; break;
                case BTN_XBOX_B: fg = D2D1::ColorF(0.95f, 0.36f, 0.34f, alpha); stroke = fg; break;
                case BTN_XBOX_X: fg = D2D1::ColorF(0.30f, 0.64f, 1.00f, alpha); stroke = fg; break;
                case BTN_XBOX_Y: fg = D2D1::ColorF(0.97f, 0.79f, 0.28f, alpha); stroke = fg; break;
                default: break;
            }
        }

        if (wide) {
            D2D1_ROUNDED_RECT rr = D2D1::RoundedRect(
                D2D1::RectF(x, cy - size * 0.40f, x + w, cy + size * 0.40f),
                size * 0.24f, size * 0.24f);
            brush_->SetColor(fill);
            d2d_context_->FillRoundedRectangle(rr, brush_.Get());
            brush_->SetColor(stroke);
            d2d_context_->DrawRoundedRectangle(rr, brush_.Get(), pressed ? 2.2f : 1.6f);
        } else if (kind >= BTN_DPAD_UP && kind <= BTN_DPAD_RIGHT) {
            // Crisp D-pad cross with active arm highlighted
            float arm = size * 0.16f;
            float outer = size * 0.44f;
            brush_->SetColor(fill);
            d2d_context_->FillRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(cx - arm, cy - outer, cx + arm, cy + outer), 3.0f, 3.0f), brush_.Get());
            d2d_context_->FillRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(cx - outer, cy - arm, cx + outer, cy + arm), 3.0f, 3.0f), brush_.Get());
            brush_->SetColor(stroke);
            d2d_context_->DrawRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(cx - arm, cy - outer, cx + arm, cy + outer), 3.0f, 3.0f), brush_.Get(), 1.2f);
            d2d_context_->DrawRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(cx - outer, cy - arm, cx + outer, cy + arm), 3.0f, 3.0f), brush_.Get(), 1.2f);

            D2D1_COLOR_F hi = pal.accent;
            hi.a *= alpha;
            brush_->SetColor(hi);
            D2D1_RECT_F hr = D2D1::RectF(cx - arm + 1.5f, cy - outer + 1.5f, cx + arm - 1.5f, cy - arm * 0.3f);
            if (kind == BTN_DPAD_DOWN) hr = D2D1::RectF(cx - arm + 1.5f, cy + arm * 0.3f, cx + arm - 1.5f, cy + outer - 1.5f);
            else if (kind == BTN_DPAD_LEFT) hr = D2D1::RectF(cx - outer + 1.5f, cy - arm + 1.5f, cx - arm * 0.3f, cy + arm - 1.5f);
            else if (kind == BTN_DPAD_RIGHT) hr = D2D1::RectF(cx + arm * 0.3f, cy - arm + 1.5f, cx + outer - 1.5f, cy + arm - 1.5f);
            d2d_context_->FillRoundedRectangle(D2D1::RoundedRect(hr, 2.0f, 2.0f), brush_.Get());
            if (hold_progress > 0.01f) draw_hold_ring(cx, cy, r + 3.5f, hold_progress, alpha, pal.accent);
            return w;
        } else {
            D2D1_ELLIPSE ell = D2D1::Ellipse(D2D1::Point2F(cx, cy), r, r);
            brush_->SetColor(fill);
            d2d_context_->FillEllipse(ell, brush_.Get());
            brush_->SetColor(stroke);
            d2d_context_->DrawEllipse(ell, brush_.Get(), pressed ? 2.2f : 1.6f);
            if (kind == BTN_STICK_PRESS) {
                brush_->SetColor(pal.accent);
                d2d_context_->DrawEllipse(D2D1::Ellipse(D2D1::Point2F(cx, cy), r + 2.5f, r + 2.5f), brush_.Get(), 1.3f, dash_stroke_.Get());
            }
        }

        // Vector PlayStation symbols for razor-sharp rendering at any DPI
        float sym = r * 0.50f;
        float sw = std::max(1.8f, size * 0.085f);
        if (kind == BTN_PS_CROSS) {
            brush_->SetColor(fg);
            d2d_context_->DrawLine(D2D1::Point2F(cx - sym, cy - sym), D2D1::Point2F(cx + sym, cy + sym), brush_.Get(), sw, round_stroke_.Get());
            d2d_context_->DrawLine(D2D1::Point2F(cx + sym, cy - sym), D2D1::Point2F(cx - sym, cy + sym), brush_.Get(), sw, round_stroke_.Get());
        } else if (kind == BTN_PS_CIRCLE) {
            brush_->SetColor(fg);
            d2d_context_->DrawEllipse(D2D1::Ellipse(D2D1::Point2F(cx, cy), sym, sym), brush_.Get(), sw);
        } else if (kind == BTN_PS_SQUARE) {
            brush_->SetColor(fg);
            d2d_context_->DrawRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(cx - sym, cy - sym, cx + sym, cy + sym), 1.5f, 1.5f), brush_.Get(), sw);
        } else if (kind == BTN_PS_TRIANGLE) {
            brush_->SetColor(fg);
            D2D1_POINT_2F p1 = D2D1::Point2F(cx, cy - sym * 1.05f);
            D2D1_POINT_2F p2 = D2D1::Point2F(cx + sym * 1.05f, cy + sym * 0.85f);
            D2D1_POINT_2F p3 = D2D1::Point2F(cx - sym * 1.05f, cy + sym * 0.85f);
            d2d_context_->DrawLine(p1, p2, brush_.Get(), sw, round_stroke_.Get());
            d2d_context_->DrawLine(p2, p3, brush_.Get(), sw, round_stroke_.Get());
            d2d_context_->DrawLine(p3, p1, brush_.Get(), sw, round_stroke_.Get());
        } else if (label && lbl_len > 0 && fmt_glyph_) {
            brush_->SetColor(fg);
            D2D1_RECT_F tr = D2D1::RectF(x, cy - size * 0.45f, x + w, cy + size * 0.45f);
            d2d_context_->DrawTextW(label, static_cast<UINT32>(lbl_len), fmt_glyph_.Get(), tr, brush_.Get());
        }

        if (hold_progress > 0.01f) {
            draw_hold_ring(cx, cy, r + 3.5f, hold_progress, alpha, pal.accent);
        }
        return w;
    }

    void render_frame(const HudFrameDesc& frame, const std::vector<HudItemDesc>& items,
                      const std::vector<HudCoverDesc>& covers, float dt) {
        if (!d2d_context_ || !swap_chain_) return;
        float eff_scale = std::clamp(frame.dpi_scale * frame.ui_scale, 0.55f, 3.0f);
        rebuild_text_formats(eff_scale);

        const Palette pal = make_palette(frame.style);
        const float global_alpha = std::clamp(frame.global_opacity, 0.05f, 1.0f);
        const bool anim = frame.animate != 0;

        d2d_context_->BeginDraw();
        d2d_context_->Clear(D2D1::ColorF(0.0f, 0.0f, 0.0f, 0.0f));

        // 1) Render Mode B in-place visual covers over recognized keyboard icons
        for (const auto& cov : covers) {
            float alpha = global_alpha * std::clamp(cov.confidence, 0.4f, 1.0f);
            float pad = 3.0f * eff_scale;
            float rx = cov.px_x - pad;
            float ry = cov.px_y - pad;
            float rw = std::max(24.0f * eff_scale, cov.width + pad * 2.0f);
            float rh = std::max(24.0f * eff_scale, cov.height + pad * 2.0f);

            if (cov.strategy == COVER_OPAQUE) {
                brush_->SetColor(argb_to_colorf(cov.bg_argb ? cov.bg_argb : 0xEB1C2434, alpha));
                d2d_context_->FillRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(rx, ry, rx + rw, ry + rh), 8.0f * eff_scale, 8.0f * eff_scale), brush_.Get());
            } else if (cov.strategy == COVER_TRANSLUCENT) {
                brush_->SetColor(argb_to_colorf(cov.bg_argb ? cov.bg_argb : 0xCC1C2434, alpha * 0.86f));
                d2d_context_->FillRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(rx, ry, rx + rw, ry + rh), 10.0f * eff_scale, 10.0f * eff_scale), brush_.Get());
            } else {
                // COVER_ADJACENT: draw crisp independent badge right beside dynamic background
                rx = cov.px_x + cov.width + 6.0f * eff_scale;
                D2D1_COLOR_F plate = pal.card_bg;
                plate.a *= alpha;
                brush_->SetColor(plate);
                d2d_context_->FillRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(rx, ry, rx + rw, ry + rh), 10.0f * eff_scale, 10.0f * eff_scale), brush_.Get());
            }

            float gsize = std::clamp(std::min(rw, rh) * 0.88f, 20.0f * eff_scale, 42.0f * eff_scale);
            float cy = ry + rh * 0.5f;
            float gx = rx + (rw - gsize) * 0.5f;
            if (cov.button_count >= 2) {
                gx = rx + 4.0f * eff_scale;
                float w0 = draw_button_glyph(gx, cy, gsize * 0.82f, cov.btn0_kind, cov.btn0_label, pal, alpha, cov.pressed != 0, 0.0f);
                draw_button_glyph(gx + w0 + 6.0f * eff_scale, cy, gsize * 0.82f, cov.btn1_kind, cov.btn1_label, pal, alpha, cov.pressed != 0, cov.hold_progress);
            } else {
                draw_button_glyph(gx, cy, gsize, cov.btn0_kind, cov.btn0_label, pal, alpha, cov.pressed != 0, cov.hold_progress);
            }
        }

        // 2) Render Mode A / Mode C prompt cards with smooth native 60 FPS animations
        std::unordered_map<uint32_t, bool> seen_ids;
        seen_ids.reserve(items.size());

        for (const auto& it : items) {
            seen_ids[it.id_hash] = true;
            auto& st = anim_states_[it.id_hash];
            float target_alpha = std::clamp(it.opacity, 0.0f, 1.0f) * global_alpha;
            if (!st.initialized || !anim) {
                st.x = it.px_x;
                st.y = it.px_y;
                st.alpha = target_alpha;
                st.press_t = it.pressed ? 1.0f : 0.0f;
                st.hold_t = it.hold_progress;
                st.initialized = true;
            } else {
                st.x = lerp_exp(st.x, it.px_x, 18.0f, dt);
                st.y = lerp_exp(st.y, it.px_y, 18.0f, dt);
                st.alpha = lerp_exp(st.alpha, target_alpha, 14.0f, dt);
                st.press_t = lerp_exp(st.press_t, it.pressed ? 1.0f : 0.0f, 24.0f, dt);
                st.hold_t = lerp_exp(st.hold_t, it.hold_progress, 20.0f, dt);
            }
            if (st.alpha < 0.02f) continue;

            float scale_bump = 1.0f + 0.045f * st.press_t + (it.emphasized ? 0.02f : 0.0f);
            float cx_card = st.x + it.width * 0.5f;
            float cy_card = st.y + it.height * 0.5f;
            d2d_context_->SetTransform(D2D1::Matrix3x2F::Scale(scale_bump, scale_bump, D2D1::Point2F(cx_card, cy_card)));

            D2D1_ROUNDED_RECT pill = D2D1::RoundedRect(
                D2D1::RectF(st.x, st.y, st.x + it.width, st.y + it.height),
                11.0f * eff_scale, 11.0f * eff_scale);

            D2D1_COLOR_F bg = it.pressed ? pal.card_pressed_bg : pal.card_bg;
            bg.a *= st.alpha;
            brush_->SetColor(bg);
            d2d_context_->FillRoundedRectangle(pill, brush_.Get());

            D2D1_COLOR_F border = (it.pressed || it.emphasized) ? pal.card_pressed_border : pal.card_border;
            border.a *= st.alpha;
            brush_->SetColor(border);
            d2d_context_->DrawRoundedRectangle(pill, brush_.Get(), (it.pressed || it.emphasized) ? 1.8f : 1.1f);

            float gsize = std::clamp(it.height * 0.72f, 20.0f * eff_scale, 36.0f * eff_scale);
            float cursor_x = st.x + 10.0f * eff_scale;
            float w0 = draw_button_glyph(
                cursor_x, cy_card, gsize, it.btn0_kind, it.btn0_label, pal, st.alpha,
                it.pressed != 0, it.button_count < 2 ? st.hold_t : 0.0f);
            cursor_x += w0;

            if (it.button_count >= 2) {
                // Draw subtle '+' combo connector
                float plus_w = 13.0f * eff_scale;
                float px = cursor_x + plus_w * 0.5f;
                D2D1_COLOR_F pc = pal.text_muted;
                pc.a *= st.alpha;
                brush_->SetColor(pc);
                float arm = 3.5f * eff_scale;
                d2d_context_->DrawLine(D2D1::Point2F(px - arm, cy_card), D2D1::Point2F(px + arm, cy_card), brush_.Get(), 1.8f, round_stroke_.Get());
                d2d_context_->DrawLine(D2D1::Point2F(px, cy_card - arm), D2D1::Point2F(px, cy_card + arm), brush_.Get(), 1.8f, round_stroke_.Get());
                cursor_x += plus_w;
                float w1 = draw_button_glyph(
                    cursor_x, cy_card, gsize, it.btn1_kind, it.btn1_label, pal, st.alpha,
                    it.pressed != 0, st.hold_t);
                cursor_x += w1;
            }

            // Action text label
            cursor_x += 9.0f * eff_scale;
            size_t alen = wcslen(it.action_label);
            if (alen > 0 && fmt_label_) {
                D2D1_COLOR_F tc = pal.text_primary;
                tc.a *= st.alpha;
                brush_->SetColor(tc);
                D2D1_RECT_F tr = D2D1::RectF(cursor_x, st.y + 2.0f, st.x + it.width - 10.0f * eff_scale, st.y + it.height - 2.0f);
                d2d_context_->DrawTextW(it.action_label, static_cast<UINT32>(alen), fmt_label_.Get(), tr, brush_.Get());
            }

            d2d_context_->SetTransform(D2D1::Matrix3x2F::Identity());
        }

        // Prune vanished animation states
        for (auto it = anim_states_.begin(); it != anim_states_.end(); ) {
            if (seen_ids.find(it->first) == seen_ids.end()) {
                it = anim_states_.erase(it);
            } else {
                ++it;
            }
        }

        // 3) Optional subtle scene pill header
        if (frame.scene_badge_visible && frame.scene_title[0] != L'\0' && fmt_badge_) {
            float bw = 156.0f * eff_scale;
            float bh = 26.0f * eff_scale;
            float bx = 18.0f * eff_scale;
            float by = 16.0f * eff_scale;
            D2D1_COLOR_F bg = pal.card_bg;
            bg.a *= global_alpha * 0.92f;
            brush_->SetColor(bg);
            d2d_context_->FillRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(bx, by, bx + bw, by + bh), bh * 0.5f, bh * 0.5f), brush_.Get());
            D2D1_COLOR_F bd = pal.accent;
            bd.a *= global_alpha * 0.55f;
            brush_->SetColor(bd);
            d2d_context_->DrawRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(bx, by, bx + bw, by + bh), bh * 0.5f, bh * 0.5f), brush_.Get(), 1.2f);
            D2D1_COLOR_F tc = pal.text_primary;
            tc.a *= global_alpha;
            brush_->SetColor(tc);
            d2d_context_->DrawTextW(frame.scene_title, static_cast<UINT32>(wcslen(frame.scene_title)), fmt_badge_.Get(), D2D1::RectF(bx + 8.0f, by, bx + bw - 8.0f, by + bh), brush_.Get());
        }

        // 4) Interactive Edit Mode frame & explicit exit instruction
        if (frame.edit_mode) {
            brush_->SetColor(D2D1::ColorF(0.17f, 0.51f, 1.00f, 0.90f));
            d2d_context_->DrawRectangle(D2D1::RectF(3.0f, 3.0f, static_cast<float>(swap_w_) - 3.0f, static_cast<float>(swap_h_) - 3.0f), brush_.Get(), 2.5f, dash_stroke_.Get());
            const wchar_t* tip = L"HUD 布局编辑模式 · 拖动调整位置 · 按 ESC 退出编辑并恢复穿透";
            float tw = 420.0f * eff_scale;
            float th = 32.0f * eff_scale;
            float tx = (static_cast<float>(swap_w_) - tw) * 0.5f;
            float ty = 16.0f * eff_scale;
            brush_->SetColor(D2D1::ColorF(0.08f, 0.24f, 0.56f, 0.94f));
            d2d_context_->FillRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(tx, ty, tx + tw, ty + th), th * 0.5f, th * 0.5f), brush_.Get());
            brush_->SetColor(D2D1::ColorF(1.0f, 1.0f, 1.0f, 0.98f));
            if (fmt_badge_) {
                d2d_context_->DrawTextW(tip, static_cast<UINT32>(wcslen(tip)), fmt_badge_.Get(), D2D1::RectF(tx, ty, tx + tw, ty + th), brush_.Get());
            }
        }

        HRESULT hr = d2d_context_->EndDraw();
        if (SUCCEEDED(hr)) {
            swap_chain_->Present(0, 0);
        } else {
            last_error_.store(static_cast<int32_t>(hr));
        }
    }

    void sync_window_geometry(const HudFrameDesc& frame) {
        HWND hwnd = hwnd_.load();
        if (!hwnd) return;
        bool want_visible = (frame.visible != 0 && frame.width >= 64 && frame.height >= 64);
        bool want_edit = (want_visible && frame.edit_mode != 0);

        if (want_edit != current_edit_mode_.load()) {
            current_edit_mode_.store(want_edit);
            LONG_PTR ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
            if (want_edit) {
                ex &= ~WS_EX_TRANSPARENT;
            } else {
                ex |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE;
                dragging_ = false;
            }
            SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex);
        }

        if (!want_visible) {
            if (current_visible_.load()) {
                ShowWindow(hwnd, SW_HIDE);
                current_visible_.store(false);
            }
            return;
        }

        if (frame.x != win_x_ || frame.y != win_y_ || frame.width != win_w_ || frame.height != win_h_ || !current_visible_.load()) {
            UINT flags = SWP_NOACTIVATE | SWP_SHOWWINDOW;
            SetWindowPos(hwnd, HWND_TOPMOST, frame.x, frame.y, frame.width, frame.height, flags);
            win_x_ = frame.x;
            win_y_ = frame.y;
            win_w_ = frame.width;
            win_h_ = frame.height;
            current_visible_.store(true);
            resize_swap_chain(frame.width, frame.height);
        }
    }

    void cleanup_graphics() {
        fmt_badge_.Reset();
        fmt_glyph_.Reset();
        fmt_label_.Reset();
        dash_stroke_.Reset();
        round_stroke_.Reset();
        brush_.Reset();
        target_bitmap_.Reset();
        dcomp_visual_.Reset();
        dcomp_target_.Reset();
        dcomp_device_.Reset();
        swap_chain_.Reset();
        dxgi_factory_.Reset();
        dwrite_factory_.Reset();
        d2d_context_.Reset();
        d2d_device_.Reset();
        d2d_factory_.Reset();
        d3d_context_.Reset();
        d3d_device_.Reset();
        if (com_inited_) {
            CoUninitialize();
            com_inited_ = false;
        }
    }

    void thread_main() {
        bool ok = init_window() && init_graphics(640, 360);
        {
            std::lock_guard<std::mutex> lk(init_mu_);
            init_ok_ = ok;
            init_done_ = true;
            running_.store(ok);
        }
        init_cv_.notify_all();
        if (!ok) {
            cleanup_graphics();
            return;
        }

        using clock = std::chrono::steady_clock;
        auto last_tick = clock::now();
        auto fps_window = last_tick;
        auto next_deadline = last_tick;
        constexpr auto kFramePeriod = std::chrono::microseconds(16667);
        uint64_t frames_in_window = 0;
        double sum_ms = 0.0;

        HANDLE wait_timer = CreateWaitableTimerExW(
            nullptr, nullptr, 0x00000002 /* CREATE_WAITABLE_TIMER_HIGH_RESOLUTION */, TIMER_ALL_ACCESS);

        HudFrameDesc cur_frame{};
        std::vector<HudItemDesc> cur_items;
        std::vector<HudCoverDesc> cur_covers;

        MSG msg{};
        while (!stop_requested_.load()) {
            while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
                if (msg.message == WM_QUIT) {
                    stop_requested_.store(true);
                    break;
                }
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            if (stop_requested_.load()) break;

            // Global ESC safety exit when edit_mode is active
            if (current_edit_mode_.load() && (GetAsyncKeyState(VK_ESCAPE) & 0x8000)) {
                exit_edit_mode_immediately(hwnd_.load());
            }

            {
                std::lock_guard<std::mutex> lk(frame_mu_);
                if (frame_dirty_) {
                    cur_frame = pending_frame_;
                    cur_items = pending_items_;
                    cur_covers = pending_covers_;
                    frame_dirty_ = false;
                }
            }

            sync_window_geometry(cur_frame);

            auto now = clock::now();
            float dt = std::chrono::duration<float>(now - last_tick).count();
            last_tick = now;

            if (current_visible_.load()) {
                auto t0 = clock::now();
                render_frame(cur_frame, cur_items, cur_covers, std::clamp(dt, 0.001f, 0.1f));
                auto t1 = clock::now();
                double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
                sum_ms += ms;
                frames_in_window++;
                {
                    std::lock_guard<std::mutex> lk(stats_mu_);
                    rendered_frames_++;
                }
                double win_s = std::chrono::duration<double>(t1 - fps_window).count();
                if (win_s >= 0.5) {
                    std::lock_guard<std::mutex> lk(stats_mu_);
                    fps_ = static_cast<double>(frames_in_window) / win_s;
                    avg_frame_ms_ = frames_in_window ? (sum_ms / static_cast<double>(frames_in_window)) : 0.0;
                    frames_in_window = 0;
                    sum_ms = 0.0;
                    fps_window = t1;
                }
                // High-resolution 60 FPS deadline pacing without global timer pollution
                next_deadline += kFramePeriod;
                auto after = clock::now();
                if (next_deadline < after - kFramePeriod) {
                    next_deadline = after;
                } else if (next_deadline > after) {
                    auto remain_us = std::chrono::duration_cast<std::chrono::microseconds>(next_deadline - after).count();
                    if (wait_timer && remain_us > 500) {
                        LARGE_INTEGER due{};
                        due.QuadPart = -static_cast<LONGLONG>(remain_us) * 10LL;
                        if (SetWaitableTimer(wait_timer, &due, 0, nullptr, nullptr, FALSE)) {
                            WaitForSingleObject(wait_timer, 32);
                        }
                    } else if (remain_us > 1500) {
                        Sleep(static_cast<DWORD>(remain_us / 1000));
                    }
                }
            } else {
                // Hidden: low-power wait (30ms) with zero GPU work
                {
                    std::lock_guard<std::mutex> lk(stats_mu_);
                    fps_ = 0.0;
                }
                next_deadline = clock::now();
                Sleep(30);
            }
        }
        if (wait_timer) CloseHandle(wait_timer);

        HWND h = hwnd_.exchange(nullptr);
        if (h && IsWindow(h)) {
            DestroyWindow(h);
        }
        if (!class_name_.empty()) {
            UnregisterClassW(class_name_.c_str(), GetModuleHandleW(nullptr));
        }
        cleanup_graphics();
        running_.store(false);
    }

    std::thread worker_;
    std::atomic<bool> running_{false};
    std::atomic<bool> stop_requested_{false};
    std::atomic<HWND> hwnd_{nullptr};
    std::atomic<bool> current_visible_{false};
    std::atomic<bool> current_edit_mode_{false};
    std::atomic<int32_t> edit_exit_requested_{0};
    std::atomic<bool> wda_excluded_{false};
    std::atomic<bool> hardware_accel_{false};
    std::atomic<int32_t> last_error_{0};
    std::atomic<float> drag_dx_{0.0f};
    std::atomic<float> drag_dy_{0.0f};

    bool dragging_ = false;
    int drag_last_x_ = 0;
    int drag_last_y_ = 0;

    std::mutex init_mu_;
    std::condition_variable init_cv_;
    bool init_done_ = false;
    bool init_ok_ = false;

    std::mutex frame_mu_;
    HudFrameDesc pending_frame_{};
    std::vector<HudItemDesc> pending_items_;
    std::vector<HudCoverDesc> pending_covers_;
    bool frame_dirty_ = false;

    std::mutex stats_mu_;
    double fps_ = 0.0;
    double avg_frame_ms_ = 0.0;
    uint64_t rendered_frames_ = 0;
    uint64_t dropped_frames_ = 0;
    wchar_t backend_name_[64]{};

    std::wstring class_name_;
    int win_x_ = 0, win_y_ = 0, win_w_ = 0, win_h_ = 0;
    int swap_w_ = 640, swap_h_ = 360;
    float text_scale_ = 0.0f;
    bool com_inited_ = false;

    ComPtr<ID3D11Device> d3d_device_;
    ComPtr<ID3D11DeviceContext> d3d_context_;
    ComPtr<IDXGIFactory2> dxgi_factory_;
    ComPtr<IDXGISwapChain1> swap_chain_;
    ComPtr<ID2D1Factory1> d2d_factory_;
    ComPtr<ID2D1Device> d2d_device_;
    ComPtr<ID2D1DeviceContext> d2d_context_;
    ComPtr<ID2D1Bitmap1> target_bitmap_;
    ComPtr<ID2D1SolidColorBrush> brush_;
    ComPtr<ID2D1StrokeStyle> round_stroke_;
    ComPtr<ID2D1StrokeStyle> dash_stroke_;
    ComPtr<IDWriteFactory> dwrite_factory_;
    ComPtr<IDWriteTextFormat> fmt_label_;
    ComPtr<IDWriteTextFormat> fmt_glyph_;
    ComPtr<IDWriteTextFormat> fmt_badge_;
    ComPtr<IDCompositionDevice> dcomp_device_;
    ComPtr<IDCompositionTarget> dcomp_target_;
    ComPtr<IDCompositionVisual> dcomp_visual_;
    std::unordered_map<uint32_t, AnimItemState> anim_states_;
};

}  // namespace

extern "C" {

__declspec(dllexport) void* hud_overlay_create() {
    auto* inst = new OverlayInstance();
    if (!inst->start()) {
        delete inst;
        return nullptr;
    }
    return inst;
}

__declspec(dllexport) void hud_overlay_destroy(void* handle) {
    if (!handle) return;
    auto* inst = reinterpret_cast<OverlayInstance*>(handle);
    inst->stop();
    delete inst;
}

__declspec(dllexport) int32_t hud_overlay_update(
    void* handle, const HudFrameDesc* desc, const HudItemDesc* items, const HudCoverDesc* covers) {
    if (!handle || !desc) return 0;
    reinterpret_cast<OverlayInstance*>(handle)->update_frame(*desc, items, covers);
    return 1;
}

__declspec(dllexport) int32_t hud_overlay_stats(void* handle, HudOverlayStats* out) {
    if (!handle || !out) return 0;
    reinterpret_cast<OverlayInstance*>(handle)->get_stats(out);
    return 1;
}

__declspec(dllexport) int32_t hud_overlay_consume_edit_events(
    void* handle, int32_t* out_exit_requested, float* out_drag_dx, float* out_drag_dy) {
    if (!handle) return 0;
    reinterpret_cast<OverlayInstance*>(handle)->consume_edit_events(
        out_exit_requested, out_drag_dx, out_drag_dy);
    return 1;
}

// Targeted client-area capture for a single verified game HWND (never captures full desktop by default).
// Returns 1 on success, 0 on failure. Writes BGRA (top-down) into out_bgra.
__declspec(dllexport) int32_t hud_capture_window_roi(
    uint64_t hwnd_val,
    int32_t roi_x, int32_t roi_y, int32_t roi_w, int32_t roi_h,
    int32_t max_w, int32_t max_h,
    uint8_t* out_bgra, int32_t out_capacity,
    int32_t* out_w, int32_t* out_h) {
    if (!hwnd_val || !out_bgra || !out_w || !out_h) return 0;
    HWND hwnd = reinterpret_cast<HWND>(static_cast<uintptr_t>(hwnd_val));
    if (!IsWindow(hwnd) || IsIconic(hwnd) || !IsWindowVisible(hwnd)) return 0;

    RECT rc{};
    if (!GetClientRect(hwnd, &rc)) return 0;
    int cw = rc.right - rc.left;
    int ch = rc.bottom - rc.top;
    if (cw <= 0 || ch <= 0) return 0;

    // Clamp ROI to window client area (0/0 means full client)
    int sx = (roi_w > 0) ? std::clamp(roi_x, 0, cw - 1) : 0;
    int sy = (roi_h > 0) ? std::clamp(roi_y, 0, ch - 1) : 0;
    int sw = (roi_w > 0) ? std::clamp(roi_w, 1, cw - sx) : cw;
    int sh = (roi_h > 0) ? std::clamp(roi_h, 1, ch - sy) : ch;

    int tw = sw;
    int th = sh;
    if (max_w > 0 && tw > max_w) {
        th = std::max(1, static_cast<int>(static_cast<int64_t>(th) * max_w / tw));
        tw = max_w;
    }
    if (max_h > 0 && th > max_h) {
        tw = std::max(1, static_cast<int>(static_cast<int64_t>(tw) * max_h / th));
        th = max_h;
    }
    int64_t needed = static_cast<int64_t>(tw) * static_cast<int64_t>(th) * 4;
    if (needed <= 0 || needed > out_capacity) return 0;

    HDC screen_dc = GetDC(nullptr);
    if (!screen_dc) return 0;

    HDC full_dc = CreateCompatibleDC(screen_dc);
    HBITMAP full_bmp = CreateCompatibleBitmap(screen_dc, cw, ch);
    HGDIOBJ old_full = SelectObject(full_dc, full_bmp);

    BOOL captured = PrintWindow(hwnd, full_dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT);
    if (!captured) {
        HDC wnd_dc = GetDC(hwnd);
        if (wnd_dc) {
            captured = BitBlt(full_dc, 0, 0, cw, ch, wnd_dc, 0, 0, SRCCOPY);
            ReleaseDC(hwnd, wnd_dc);
        }
    }

    int32_t result = 0;
    if (captured) {
        BITMAPINFO bmi{};
        bmi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        bmi.bmiHeader.biWidth = tw;
        bmi.bmiHeader.biHeight = -th;  // top-down
        bmi.bmiHeader.biPlanes = 1;
        bmi.bmiHeader.biBitCount = 32;
        bmi.bmiHeader.biCompression = BI_RGB;

        void* bits = nullptr;
        HDC dst_dc = CreateCompatibleDC(screen_dc);
        HBITMAP dst_bmp = CreateDIBSection(dst_dc, &bmi, DIB_RGB_COLORS, &bits, nullptr, 0);
        if (dst_bmp && bits) {
            HGDIOBJ old_dst = SelectObject(dst_dc, dst_bmp);
            SetStretchBltMode(dst_dc, HALFTONE);
            SetBrushOrgEx(dst_dc, 0, 0, nullptr);
            if (StretchBlt(dst_dc, 0, 0, tw, th, full_dc, sx, sy, sw, sh, SRCCOPY)) {
                std::memcpy(out_bgra, bits, static_cast<size_t>(needed));
                *out_w = tw;
                *out_h = th;
                result = 1;
            }
            SelectObject(dst_dc, old_dst);
        }
        if (dst_bmp) DeleteObject(dst_bmp);
        if (dst_dc) DeleteDC(dst_dc);
    }

    SelectObject(full_dc, old_full);
    DeleteObject(full_bmp);
    DeleteDC(full_dc);
    ReleaseDC(nullptr, screen_dc);
    return result;
}

__declspec(dllexport) int32_t hud_abi_version() {
    return 1;
}

// Fast native C++20 coarse-to-fine ZNCC template matcher (migrated to C++ after benchmark showed
// NumPy full-frame 1280x720 FFT ZNCC at ~430ms). Evaluates exact ZNCC on 2x-strided coarse grid
// using integral sums + SIMD-friendly float32 inner loop, then refines top peaks at 1px precision.
// Returns 1 if best score >= min_score, writing best_x, best_y, best_score.
__declspec(dllexport) int32_t hud_match_template_zncc(
    const float* img, int32_t iw, int32_t ih,
    const float* tpl, int32_t tw, int32_t th,
    float min_score,
    int32_t* out_x, int32_t* out_y, float* out_score) {
    if (!img || !tpl || !out_x || !out_y || !out_score) return 0;
    if (tw < 4 || th < 4 || tw > iw || th > ih) return 0;

    const int n_pix = tw * th;
    double tpl_sum = 0.0;
    for (int i = 0; i < n_pix; ++i) tpl_sum += tpl[i];
    const float tpl_mean = static_cast<float>(tpl_sum / n_pix);

    std::vector<float> tpl_zm(n_pix);
    double tpl_sq = 0.0;
    for (int i = 0; i < n_pix; ++i) {
        float v = tpl[i] - tpl_mean;
        tpl_zm[i] = v;
        tpl_sq += static_cast<double>(v) * v;
    }
    const float tpl_norm = static_cast<float>(std::sqrt(tpl_sq));
    if (tpl_norm < 1e-5f) return 0;

    // 2D prefix sums (integral image) for O(1) window mean & variance
    const int pw = iw + 1;
    std::vector<double> sat1(static_cast<size_t>(ih + 1) * pw, 0.0);
    std::vector<double> sat2(static_cast<size_t>(ih + 1) * pw, 0.0);
    for (int y = 0; y < ih; ++y) {
        double row1 = 0.0, row2 = 0.0;
        const float* src = img + static_cast<size_t>(y) * iw;
        double* prev1 = sat1.data() + static_cast<size_t>(y) * pw;
        double* cur1 = prev1 + pw;
        double* prev2 = sat2.data() + static_cast<size_t>(y) * pw;
        double* cur2 = prev2 + pw;
        for (int x = 0; x < iw; ++x) {
            double v = src[x];
            row1 += v;
            row2 += v * v;
            cur1[x + 1] = prev1[x + 1] + row1;
            cur2[x + 1] = prev2[x + 1] + row2;
        }
    }

    auto eval_zncc = [&](int x, int y) -> float {
        const size_t r0 = static_cast<size_t>(y) * pw;
        const size_t r1 = static_cast<size_t>(y + th) * pw;
        const double s1 = sat1[r1 + x + tw] - sat1[r0 + x + tw] - sat1[r1 + x] + sat1[r0 + x];
        const double s2 = sat2[r1 + x + tw] - sat2[r0 + x + tw] - sat2[r1 + x] + sat2[r0 + x];
        const double var = s2 - (s1 * s1) / static_cast<double>(n_pix);
        if (var <= 1e-6) return -1.0f;
        const float denom = static_cast<float>(std::sqrt(var)) * tpl_norm;
        if (denom <= 1e-5f) return -1.0f;

        float dot = 0.0f;
        for (int ty = 0; ty < th; ++ty) {
            const float* im_row = img + static_cast<size_t>(y + ty) * iw + x;
            const float* tp_row = tpl_zm.data() + static_cast<size_t>(ty) * tw;
            for (int tx = 0; tx < tw; ++tx) {
                dot += im_row[tx] * tp_row[tx];
            }
        }
        return std::clamp(dot / denom, -1.0f, 1.0f);
    };

    const int max_y = ih - th;
    const int max_x = iw - tw;
    const int stride = (iw >= 480 && tw >= 16 && th >= 16) ? 2 : 1;

    struct Peak { int x; int y; float score; };
    std::vector<Peak> peaks;
    peaks.reserve(16);
    float coarse_floor = std::max(0.35f, min_score - 0.35f);

    for (int y = 0; y <= max_y; y += stride) {
        for (int x = 0; x <= max_x; x += stride) {
            float sc = eval_zncc(x, y);
            if (sc >= coarse_floor) {
                if (peaks.size() < 16) {
                    peaks.push_back({x, y, sc});
                } else {
                    auto min_it = std::min_element(peaks.begin(), peaks.end(),
                        [](const Peak& a, const Peak& b) { return a.score < b.score; });
                    if (sc > min_it->score) *min_it = {x, y, sc};
                }
            }
        }
    }

    float best_sc = -1.0f;
    int best_x = 0, best_y = 0;
    if (stride == 1) {
        for (const auto& p : peaks) {
            if (p.score > best_sc) { best_sc = p.score; best_x = p.x; best_y = p.y; }
        }
    } else {
        for (const auto& p : peaks) {
            int y0 = std::max(0, p.y - stride);
            int y1 = std::min(max_y, p.y + stride);
            int x0 = std::max(0, p.x - stride);
            int x1 = std::min(max_x, p.x + stride);
            for (int y = y0; y <= y1; ++y) {
                for (int x = x0; x <= x1; ++x) {
                    float sc = eval_zncc(x, y);
                    if (sc > best_sc) { best_sc = sc; best_x = x; best_y = y; }
                }
            }
        }
    }

    *out_x = best_x;
    *out_y = best_y;
    *out_score = best_sc;
    return (best_sc >= min_score) ? 1 : 0;
}

}  // extern "C"
