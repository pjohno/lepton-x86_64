// SPDX-License-Identifier: MIT
// PC side of Lepton's OpenXR bridge: listens on a Unix socket for the Android
// runtime (../guest/runtime.cc) and makes its calls on the PC's OpenXR runtime.
// Each Android process gets its own forked worker, so a crash ends one app only.
#include <dlfcn.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>

#include <atomic>
#include <fstream>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#include <vulkan/vulkan.h>
#define XR_USE_GRAPHICS_API_VULKAN
#define XR_USE_TIMESPEC
#include <openxr/openxr.h>
#include <openxr/openxr_platform.h>
#include <openxr/openxr_loader_negotiation.h>

#include "../protocol.h"

static void say(const char* f, ...) {
    va_list a;
    va_start(a, f);
    fprintf(stderr, "lepton-openxr-bridge[%d]: ", getpid());
    vfprintf(stderr, f, a);
    fputc('\n', stderr);
    va_end(a);
}

// ---------------------------------------------------------------- PC runtime

static std::string slurp(const std::string& p) {
    std::ifstream f(p);
    std::stringstream s;
    s << f.rdbuf();
    return s.str();
}
// Value of the first "key" : "string" (or first string of an array) in simple JSON.
static std::string jsonString(const std::string& s, const std::string& key) {
    size_t k = s.find("\"" + key + "\"");
    if (k == std::string::npos) return "";
    size_t a = s.find('"', s.find(':', k) + 1);
    if (a == std::string::npos) return "";
    std::string out;
    for (size_t i = a + 1; i < s.size() && s[i] != '"'; i++) out += s[i] == '\\' && i + 1 < s.size() ? s[++i] : s[i];
    return out;
}
// XR_RUNTIME_JSON, then the user's active runtime, then the SteamVR that is
// registered with OpenVR (Steam does not always register it with OpenXR).
static std::string runtimeLibrary() {
    std::string home = getenv("HOME") ? getenv("HOME") : "";
    std::string config = getenv("XDG_CONFIG_HOME") ? getenv("XDG_CONFIG_HOME") : home + "/.config";
    std::vector<std::string> manifests;
    if (const char* e = getenv("XR_RUNTIME_JSON")) manifests.push_back(e);
    manifests.push_back(config + "/openxr/1/active_runtime.json");
    std::string steamvr = jsonString(slurp(config + "/openvr/openvrpaths.vrpath"), "runtime");
    if (!steamvr.empty()) manifests.push_back(steamvr + "/steamxr_linux64.json");
    manifests.push_back("/etc/xdg/openxr/1/active_runtime.json");
    for (auto& m : manifests) {
        std::string lib = jsonString(slurp(m), "library_path");
        if (lib.empty()) continue;
        if (lib.find('/') != std::string::npos && lib[0] != '/') lib = m.substr(0, m.rfind('/') + 1) + lib;
        say("OpenXR runtime %s", lib.c_str());
        return lib;
    }
    return "";
}

#define XR_CORE(X) X(DestroyInstance) X(GetInstanceProperties) X(PollEvent) X(GetSystem) X(GetSystemProperties) \
    X(EnumerateEnvironmentBlendModes) X(CreateSession) X(DestroySession) X(BeginSession) X(EndSession) X(RequestExitSession) \
    X(EnumerateReferenceSpaces) X(CreateReferenceSpace) X(GetReferenceSpaceBoundsRect) X(CreateActionSpace) X(LocateSpace) X(DestroySpace) \
    X(EnumerateViewConfigurations) X(GetViewConfigurationProperties) X(EnumerateViewConfigurationViews) X(EnumerateSwapchainFormats) \
    X(CreateSwapchain) X(DestroySwapchain) X(EnumerateSwapchainImages) X(AcquireSwapchainImage) X(WaitSwapchainImage) X(ReleaseSwapchainImage) \
    X(WaitFrame) X(BeginFrame) X(EndFrame) X(LocateViews) X(StringToPath) X(PathToString) X(CreateActionSet) X(DestroyActionSet) \
    X(CreateAction) X(DestroyAction) X(SuggestInteractionProfileBindings) X(AttachSessionActionSets) X(GetCurrentInteractionProfile) \
    X(GetActionStateBoolean) X(GetActionStateFloat) X(GetActionStateVector2f) X(GetActionStatePose) X(SyncActions) \
    X(EnumerateBoundSourcesForAction) X(GetInputSourceLocalizedName) X(ApplyHapticFeedback) X(StopHapticFeedback) \
    X(GetVulkanGraphicsRequirements2KHR) X(CreateVulkanInstanceKHR) X(GetVulkanGraphicsDevice2KHR) X(CreateVulkanDeviceKHR)
#define XR_OPTIONAL(X) X(GetVisibilityMaskKHR) X(ConvertTimespecTimeToTimeKHR) X(ConvertTimeToTimespecTimeKHR) X(EnumerateDisplayRefreshRatesFB) \
    X(GetDisplayRefreshRateFB) X(RequestDisplayRefreshRateFB) X(CreateHandTrackerEXT) X(DestroyHandTrackerEXT) X(LocateHandJointsEXT)

static PFN_xrGetInstanceProcAddr gGipa;
static struct {
#define X(n) PFN_xr##n n = nullptr;
    XR_CORE(X) XR_OPTIONAL(X)
#undef X
} xr;

// Extensions whose calls, structs and events this bridge carries. Anything else
// the PC runtime has stays hidden, so apps use their fallback.
static const char* const kForwarded[] = {
    "XR_KHR_composition_layer_cylinder", "XR_KHR_visibility_mask", "XR_KHR_convert_timespec_time", "XR_KHR_locate_spaces",
    "XR_KHR_generic_controller", "XR_FB_display_refresh_rate", "XR_EXT_hand_tracking", "XR_EXT_local_floor", "XR_EXT_palm_pose",
    "XR_EXT_user_presence", "XR_EXT_eye_gaze_interaction", "XR_EXT_hand_interaction", "XR_EXT_hp_mixed_reality_controller",
    "XR_HTC_vive_cosmos_controller_interaction", "XR_HTC_vive_focus3_controller_interaction", "XR_VALVE_frame_controller_interaction",
};
static bool forwarded(const char* n) {
    for (auto* f : kForwarded) if (!strcmp(f, n)) return true;
    return false;
}

static bool loadRuntime() {
    static bool ok = [] {
        std::string lib = runtimeLibrary();
        if (lib.empty()) { say("no OpenXR runtime is installed; is SteamVR installed?"); return false; }
        void* h = dlopen(lib.c_str(), RTLD_NOW | RTLD_LOCAL);
        if (!h) { say("%s", dlerror()); return false; }
        auto negotiate = (PFN_xrNegotiateLoaderRuntimeInterface)dlsym(h, "xrNegotiateLoaderRuntimeInterface");
        XrNegotiateLoaderInfo i{XR_LOADER_INTERFACE_STRUCT_LOADER_INFO, XR_LOADER_INFO_STRUCT_VERSION, sizeof i, 1, XR_CURRENT_LOADER_RUNTIME_VERSION,
                                XR_MAKE_VERSION(1, 0, 0), XR_MAKE_VERSION(1, 0x3ff, 0xfff)};
        XrNegotiateRuntimeRequest r{XR_LOADER_INTERFACE_STRUCT_RUNTIME_REQUEST, XR_RUNTIME_INFO_STRUCT_VERSION, sizeof r, 0, 0, nullptr};
        XrResult res = negotiate ? negotiate(&i, &r) : XR_ERROR_INITIALIZATION_FAILED;
        if (XR_FAILED(res) || !r.getInstanceProcAddr) { say("runtime negotiation failed: %d", res); return false; }
        gGipa = r.getInstanceProcAddr;
        return true;
    }();
    return ok;
}
template <class F> static bool proc(XrInstance i, const char* n, F* f) {
    return XR_SUCCEEDED(gGipa(i, n, (PFN_xrVoidFunction*)f)) && *f;
}

// ---------------------------------------------------------------- state

enum Kind : uint8_t { INSTANCE = 1, SESSION, SPACE, SWAPCHAIN, ACTION_SET, ACTION, HAND };
struct Entry { Kind kind; uint64_t handle; };
static std::mutex gMap;
static std::unordered_map<uint64_t, Entry> gHandles;
static uint64_t gNext = 0x1000;

template <class H> static uint64_t add(Kind k, H h) {
    std::lock_guard<std::mutex> l(gMap);
    gHandles[++gNext] = {k, (uint64_t)h};
    return gNext;
}
template <class H> static H find(Kind k, uint64_t id) {
    std::lock_guard<std::mutex> l(gMap);
    auto i = gHandles.find(id);
    return i != gHandles.end() && i->second.kind == k ? (H)i->second.handle : (H)0;
}
template <class H> static H drop(Kind k, uint64_t id) {
    std::lock_guard<std::mutex> l(gMap);
    auto i = gHandles.find(id);
    if (i == gHandles.end() || i->second.kind != k) return (H)0;
    H h = (H)i->second.handle;
    gHandles.erase(i);
    return h;
}

static XrInstance gInstance;
static XrSystemId gSystem;
static XrSession gSession;
static uint64_t gSessionId;
static VkInstance gVkInstance;
static VkPhysicalDevice gPhys;
static VkDevice gDev;
static VkQueue gQueue;
static uint32_t gFamily;
static VkCommandPool gPool;
static PFN_vkImportSemaphoreFdKHR gImportSemaphore;
static PFN_vkGetMemoryFdPropertiesKHR gFdProperties;
static std::mutex gQueueLock;  // the PC runtime uses our queue inside its frame and image calls
static std::atomic<uint64_t> gFrames{0};

struct Chain {
    XrSwapchain h;
    XrSwapchainCreateInfo ci;
    uint32_t layers;
    std::vector<VkImage> image;
    std::vector<VkBuffer> buffer;
    std::vector<VkDeviceMemory> mem;
    std::vector<VkSemaphore> sem;
    std::vector<VkFence> fence;
    std::vector<bool> busy;
    std::vector<VkCommandBuffer> cmd;
};

static void freeChain(Chain* c) {
    std::lock_guard<std::mutex> l(gQueueLock);
    vkDeviceWaitIdle(gDev);
    for (auto b : c->buffer) vkDestroyBuffer(gDev, b, nullptr);
    for (auto m : c->mem) vkFreeMemory(gDev, m, nullptr);
    for (auto s : c->sem) vkDestroySemaphore(gDev, s, nullptr);
    for (auto f : c->fence) vkDestroyFence(gDev, f, nullptr);
    if (!c->cmd.empty()) vkFreeCommandBuffers(gDev, gPool, c->cmd.size(), c->cmd.data());
    xr.DestroySwapchain(c->h);
    delete c;
}

static XrResult ensureSystem() {
    if (gSystem) return XR_SUCCESS;
    XrSystemGetInfo i{XR_TYPE_SYSTEM_GET_INFO, nullptr, XR_FORM_FACTOR_HEAD_MOUNTED_DISPLAY};
    return xr.GetSystem(gInstance, &i, &gSystem);
}
static XrResult ensureVulkan() {
    if (gDev) return XR_SUCCESS;
    XrResult r = ensureSystem();
    if (XR_FAILED(r)) return r;
    XrGraphicsRequirementsVulkan2KHR req{XR_TYPE_GRAPHICS_REQUIREMENTS_VULKAN2_KHR};
    if (XR_FAILED(r = xr.GetVulkanGraphicsRequirements2KHR(gInstance, gSystem, &req))) return r;
    VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO, nullptr, "lepton-openxr-bridge", 1, "lepton", 1, VK_API_VERSION_1_1};
    VkInstanceCreateInfo ii{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, nullptr, 0, &app, 0, nullptr, 0, nullptr};
    XrVulkanInstanceCreateInfoKHR xi{XR_TYPE_VULKAN_INSTANCE_CREATE_INFO_KHR, nullptr, gSystem, 0, vkGetInstanceProcAddr, &ii, nullptr};
    VkResult v = VK_SUCCESS;
    if (XR_FAILED(r = xr.CreateVulkanInstanceKHR(gInstance, &xi, &gVkInstance, &v)) || v) { say("Vulkan instance: %d %d", r, v); return XR_ERROR_RUNTIME_FAILURE; }
    XrVulkanGraphicsDeviceGetInfoKHR gi{XR_TYPE_VULKAN_GRAPHICS_DEVICE_GET_INFO_KHR, nullptr, gSystem, gVkInstance};
    if (XR_FAILED(r = xr.GetVulkanGraphicsDevice2KHR(gInstance, &gi, &gPhys))) return r;
    uint32_t n = 0;
    vkGetPhysicalDeviceQueueFamilyProperties(gPhys, &n, nullptr);
    std::vector<VkQueueFamilyProperties> f(n);
    vkGetPhysicalDeviceQueueFamilyProperties(gPhys, &n, f.data());
    for (gFamily = 0; gFamily < n && !(f[gFamily].queueFlags & VK_QUEUE_GRAPHICS_BIT);) gFamily++;
    float prio = 1;
    VkDeviceQueueCreateInfo qi{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO, nullptr, 0, gFamily, 1, &prio};
    const char* ext[] = {"VK_KHR_external_memory_fd", "VK_EXT_external_memory_dma_buf", "VK_KHR_external_semaphore_fd"};
    VkDeviceCreateInfo di{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, nullptr, 0, 1, &qi, 0, nullptr, 3, ext, nullptr};
    XrVulkanDeviceCreateInfoKHR xd{XR_TYPE_VULKAN_DEVICE_CREATE_INFO_KHR, nullptr, gSystem, 0, vkGetInstanceProcAddr, gPhys, &di, nullptr};
    if (XR_FAILED(r = xr.CreateVulkanDeviceKHR(gInstance, &xd, &gDev, &v)) || v) { say("Vulkan device: %d %d", r, v); gDev = nullptr; return XR_ERROR_RUNTIME_FAILURE; }
    vkGetDeviceQueue(gDev, gFamily, 0, &gQueue);
    VkCommandPoolCreateInfo pi{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, nullptr, 0, gFamily};
    vkCreateCommandPool(gDev, &pi, nullptr, &gPool);
    gImportSemaphore = (PFN_vkImportSemaphoreFdKHR)vkGetDeviceProcAddr(gDev, "vkImportSemaphoreFdKHR");
    gFdProperties = (PFN_vkGetMemoryFdPropertiesKHR)vkGetDeviceProcAddr(gDev, "vkGetMemoryFdPropertiesKHR");
    return gImportSemaphore && gFdProperties ? XR_SUCCESS : XR_ERROR_RUNTIME_FAILURE;
}
static void endSession() {
    if (!gSession) return;
    std::vector<Chain*> chains;
    {
        std::lock_guard<std::mutex> l(gMap);
        for (auto i = gHandles.begin(); i != gHandles.end();) {
            Kind k = i->second.kind;
            if (k == SWAPCHAIN) chains.push_back((Chain*)i->second.handle);
            i = k == SWAPCHAIN || k == SPACE || k == HAND || k == SESSION ? gHandles.erase(i) : std::next(i);
        }
    }
    for (auto* c : chains) freeChain(c);
    xr.DestroySession(gSession);
    say("session ended after %llu frames", (unsigned long long)gFrames.load());
    gSession = XR_NULL_HANDLE; gSessionId = 0; gFrames = 0;
}
static void endInstance() {
    endSession();
    if (gDev) { vkDeviceWaitIdle(gDev); vkDestroyCommandPool(gDev, gPool, nullptr); vkDestroyDevice(gDev, nullptr); gDev = nullptr; }
    if (gVkInstance) { vkDestroyInstance(gVkInstance, nullptr); gVkInstance = nullptr; }
    if (gInstance) { xr.DestroyInstance(gInstance); gInstance = XR_NULL_HANDLE; }
    gSystem = 0;
    std::lock_guard<std::mutex> l(gMap);
    gHandles.clear();
}

// ---------------------------------------------------------------- images

static bool attach(Chain* c, uint64_t bytes, LxrBuf& q) {
    uint32_t n = c->image.size(), texel = lxrTexelSize(c->ci.format);
    if (!c->buffer.empty() || (uint32_t)q.nfd != n || bytes != lxrMipOffset(c->ci.width, c->ci.height, c->layers, texel, c->ci.mipCount)) return false;
    c->cmd.resize(n);
    std::lock_guard<std::mutex> l(gQueueLock);
    VkCommandBufferAllocateInfo ai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, nullptr, gPool, VK_COMMAND_BUFFER_LEVEL_PRIMARY, n};
    if (vkAllocateCommandBuffers(gDev, &ai, c->cmd.data())) { c->cmd.clear(); return false; }
    for (uint32_t i = 0; i < n; i++) {
        VkExternalMemoryBufferCreateInfo eb{VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_BUFFER_CREATE_INFO, nullptr, VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT};
        VkBufferCreateInfo bi{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, &eb, 0, bytes, VK_BUFFER_USAGE_TRANSFER_SRC_BIT, VK_SHARING_MODE_EXCLUSIVE, 0, nullptr};
        VkBuffer b;
        if (vkCreateBuffer(gDev, &bi, nullptr, &b)) return false;
        c->buffer.push_back(b);
        VkMemoryRequirements mr;
        vkGetBufferMemoryRequirements(gDev, b, &mr);
        VkMemoryFdPropertiesKHR fp{VK_STRUCTURE_TYPE_MEMORY_FD_PROPERTIES_KHR};
        if (gFdProperties(gDev, VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT, q.fds[i], &fp)) return false;
        uint32_t types = mr.memoryTypeBits & fp.memoryTypeBits;
        off_t size = lseek(q.fds[i], 0, SEEK_END);  // never trust the guest's allocation size
        if (!types || size < 0 || (uint64_t)size < mr.size) { say("shared buffer unusable: types %x, %lld of %llu bytes", types, (long long)size, (unsigned long long)mr.size); return false; }
        VkMemoryDedicatedAllocateInfo de{VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO, nullptr, VK_NULL_HANDLE, b};
        int fd = q.takeFd(i);
        VkImportMemoryFdInfoKHR im{VK_STRUCTURE_TYPE_IMPORT_MEMORY_FD_INFO_KHR, &de, VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT, fd};
        VkMemoryAllocateInfo ma{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, &im, (VkDeviceSize)size, (uint32_t)__builtin_ctz(types)};
        VkDeviceMemory m;
        if (VkResult r = vkAllocateMemory(gDev, &ma, nullptr, &m)) { close(fd); say("cannot import the shared buffer: %d", r); return false; }
        c->mem.push_back(m);
        if (vkBindBufferMemory(gDev, b, m, 0)) return false;
        VkSemaphoreCreateInfo si{VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO};
        VkFenceCreateInfo fi{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        VkSemaphore s;
        VkFence f;
        if (vkCreateSemaphore(gDev, &si, nullptr, &s)) return false;
        c->sem.push_back(s);
        if (vkCreateFence(gDev, &fi, nullptr, &f)) return false;
        c->fence.push_back(f);
        c->busy.push_back(false);

        VkCommandBuffer cb = c->cmd[i];
        VkCommandBufferBeginInfo be{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        vkBeginCommandBuffer(cb, &be);
        VkImageMemoryBarrier ib{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER, nullptr, 0, VK_ACCESS_TRANSFER_WRITE_BIT, VK_IMAGE_LAYOUT_UNDEFINED,
                                VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_QUEUE_FAMILY_IGNORED, VK_QUEUE_FAMILY_IGNORED, c->image[i],
                                {VK_IMAGE_ASPECT_COLOR_BIT, 0, c->ci.mipCount, 0, c->layers}};
        VkBufferMemoryBarrier bb{VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER, nullptr, 0, VK_ACCESS_TRANSFER_READ_BIT, VK_QUEUE_FAMILY_EXTERNAL, gFamily, b, 0, VK_WHOLE_SIZE};
        vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, nullptr, 1, &bb, 1, &ib);
        for (uint32_t k = 0; k < c->ci.mipCount; k++) {
            VkBufferImageCopy cp{lxrMipOffset(c->ci.width, c->ci.height, c->layers, texel, k), 0, 0, {VK_IMAGE_ASPECT_COLOR_BIT, k, 0, c->layers}, {0, 0, 0},
                                 {std::max(1u, c->ci.width >> k), std::max(1u, c->ci.height >> k), 1}};
            vkCmdCopyBufferToImage(cb, b, c->image[i], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &cp);
        }
        ib.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT; ib.dstAccessMask = VK_ACCESS_COLOR_ATTACHMENT_READ_BIT | VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT;
        ib.oldLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL; ib.newLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
        vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT, 0, 0, nullptr, 0, nullptr, 1, &ib);
        if (vkEndCommandBuffer(cb)) return false;
    }
    return true;
}

// Diagnostics: "touch <socket>.snap" saves the next released image of every
// swapchain as <socket>.<swapchain width>.<layer>.ppm, scaled down 4x.
static std::string gSnap;
static void snapshot(Chain* c, uint32_t i) {
    if (gSnap.empty() || access((gSnap + ".snap").c_str(), F_OK) || (c->ci.format != 43 && c->ci.format != 37 && c->ci.format != 50 && c->ci.format != 44)) return;
    unlink((gSnap + ".snap").c_str());
    uint64_t bytes = (uint64_t)c->ci.width * c->ci.height * 4 * c->layers;
    VkBufferCreateInfo bi{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, nullptr, 0, bytes, VK_BUFFER_USAGE_TRANSFER_DST_BIT, VK_SHARING_MODE_EXCLUSIVE, 0, nullptr};
    VkBuffer b = nullptr;
    VkDeviceMemory m = nullptr;
    VkCommandBuffer cb = nullptr;
    void* p = nullptr;
    vkCreateBuffer(gDev, &bi, nullptr, &b);
    VkMemoryRequirements mr;
    vkGetBufferMemoryRequirements(gDev, b, &mr);
    VkPhysicalDeviceMemoryProperties mp;
    vkGetPhysicalDeviceMemoryProperties(gPhys, &mp);
    uint32_t t = 0;
    const VkFlags want = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT | VK_MEMORY_PROPERTY_HOST_CACHED_BIT;
    while (t < mp.memoryTypeCount && !(mr.memoryTypeBits >> t & 1 && (mp.memoryTypes[t].propertyFlags & want) == want)) t++;
    VkMemoryAllocateInfo ma{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, nullptr, mr.size, t};
    VkCommandBufferAllocateInfo ai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, nullptr, gPool, VK_COMMAND_BUFFER_LEVEL_PRIMARY, 1};
    std::lock_guard<std::mutex> l(gQueueLock);
    if (t < mp.memoryTypeCount && !vkAllocateMemory(gDev, &ma, nullptr, &m) && !vkBindBufferMemory(gDev, b, m, 0) && !vkAllocateCommandBuffers(gDev, &ai, &cb)) {
        VkCommandBufferBeginInfo be{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        vkBeginCommandBuffer(cb, &be);
        VkBufferCopy r{0, 0, bytes};
        vkCmdCopyBuffer(cb, c->buffer[i], b, 1, &r);
        vkEndCommandBuffer(cb);
        VkSubmitInfo su{VK_STRUCTURE_TYPE_SUBMIT_INFO, nullptr, 0, nullptr, nullptr, 1, &cb, 0, nullptr};
        if (!vkQueueSubmit(gQueue, 1, &su, nullptr) && !vkQueueWaitIdle(gQueue) && !vkMapMemory(gDev, m, 0, bytes, 0, &p)) {
            bool bgr = c->ci.format == 50 || c->ci.format == 44;
            for (uint32_t k = 0; k < c->layers; k++) {
                std::string name = gSnap + "." + std::to_string(c->ci.width) + "." + std::to_string(k) + ".ppm";
                if (FILE* f = fopen(name.c_str(), "wb")) {
                    uint32_t w = c->ci.width / 4, h = c->ci.height / 4;
                    fprintf(f, "P6 %u %u 255\n", w, h);
                    for (uint32_t y = 0; y < h; y++) for (uint32_t x = 0; x < w; x++) {
                        const uint8_t* s = (uint8_t*)p + (((uint64_t)k * c->ci.height + y * 4) * c->ci.width + x * 4) * 4;
                        uint8_t o[3] = {s[bgr ? 2 : 0], s[1], s[bgr ? 0 : 2]};
                        fwrite(o, 1, 3, f);
                    }
                    fclose(f);
                    say("snapshot %s", name.c_str());
                }
            }
        }
    }
    if (cb) vkFreeCommandBuffers(gDev, gPool, 1, &cb);
    vkDestroyBuffer(gDev, b, nullptr);
    if (m) vkFreeMemory(gDev, m, nullptr);
}

static XrResult release(Chain* c, uint32_t i, LxrBuf& q) {
    if (i >= c->buffer.size()) return XR_ERROR_VALIDATION_FAILURE;
    if (c->busy[i]) {
        // The previous copy waits on the app's GPU work; a stuck app must not hang SteamVR's queue users.
        if (vkWaitForFences(gDev, 1, &c->fence[i], VK_TRUE, 2000000000ull)) return XR_ERROR_RUNTIME_FAILURE;
        vkResetFences(gDev, 1, &c->fence[i]);
        c->busy[i] = false;
    }
    bool wait = q.nfd > 0;
    if (wait) {
        int fd = q.takeFd(0);
        VkImportSemaphoreFdInfoKHR im{VK_STRUCTURE_TYPE_IMPORT_SEMAPHORE_FD_INFO_KHR, nullptr, c->sem[i], VK_SEMAPHORE_IMPORT_TEMPORARY_BIT,
                                      VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_SYNC_FD_BIT, fd};
        if (gImportSemaphore(gDev, &im)) { close(fd); return XR_ERROR_RUNTIME_FAILURE; }
    }
    VkPipelineStageFlags st = VK_PIPELINE_STAGE_ALL_COMMANDS_BIT;
    VkSubmitInfo su{VK_STRUCTURE_TYPE_SUBMIT_INFO, nullptr, wait ? 1u : 0u, &c->sem[i], &st, 1, &c->cmd[i], 0, nullptr};
    std::unique_lock<std::mutex> l(gQueueLock);
    if (vkQueueSubmit(gQueue, 1, &su, c->fence[i])) return XR_ERROR_RUNTIME_FAILURE;
    c->busy[i] = true;
    if (!gSnap.empty()) { l.unlock(); snapshot(c, i); l.lock(); }
    XrSwapchainImageReleaseInfo ri{XR_TYPE_SWAPCHAIN_IMAGE_RELEASE_INFO};
    return xr.ReleaseSwapchainImage(c->h, &ri);
}

// ---------------------------------------------------------------- dispatch

template <class T, class F> static XrResult list(LxrBuf& r, F f, T init = T{}) {
    uint32_t n = 0;
    XrResult res = f(0, &n, nullptr);
    if (XR_FAILED(res)) return res;
    std::vector<T> v(n, init);
    if (n && XR_FAILED(res = f(n, &n, v.data()))) return res;
    r.put(n);
    r.bytes(v.data(), n * sizeof(T));
    return XR_SUCCESS;
}
template <class F> static XrResult text(LxrBuf& r, F f) {
    uint32_t n = 0;
    XrResult res = f(0, &n, nullptr);
    if (XR_FAILED(res)) return res;
    std::vector<char> v(n + 1, 0);
    if (XR_FAILED(res = f(n, &n, v.data()))) return res;
    r.str(v.data());
    return XR_SUCCESS;
}

static XrResult createInstance(LxrBuf& q, LxrBuf& r) {
    if (gInstance) return XR_ERROR_LIMIT_REACHED;
    XrInstanceCreateInfo ci{XR_TYPE_INSTANCE_CREATE_INFO};
    ci.applicationInfo = q.get<XrApplicationInfo>();
    ci.applicationInfo.applicationName[XR_MAX_APPLICATION_NAME_SIZE - 1] = ci.applicationInfo.engineName[XR_MAX_ENGINE_NAME_SIZE - 1] = 0;
    std::vector<std::string> names{XR_KHR_VULKAN_ENABLE2_EXTENSION_NAME};
    for (uint32_t n = q.count(4); n; n--) {
        char s[XR_MAX_EXTENSION_NAME_SIZE];
        if (!q.text(s, sizeof s)) return XR_ERROR_VALIDATION_FAILURE;
        if (!forwarded(s)) return XR_ERROR_EXTENSION_NOT_PRESENT;
        names.push_back(s);
    }
    std::vector<const char*> p;
    for (auto& s : names) p.push_back(s.c_str());
    ci.enabledExtensionCount = p.size(); ci.enabledExtensionNames = p.data();
    PFN_xrCreateInstance create;
    if (!proc(XR_NULL_HANDLE, "xrCreateInstance", &create)) return XR_ERROR_RUNTIME_FAILURE;
    XrResult res = create(&ci, &gInstance);
    say("instance for \"%s\": %d", ci.applicationInfo.applicationName, res);
    if (XR_FAILED(res)) { gInstance = XR_NULL_HANDLE; return res; }
#define X(n) if (!proc(gInstance, "xr" #n, &xr.n)) { say("the runtime lacks xr" #n); endInstance(); return XR_ERROR_RUNTIME_FAILURE; }
    XR_CORE(X)
#undef X
#define X(n) proc(gInstance, "xr" #n, &xr.n);
    XR_OPTIONAL(X)
#undef X
    r.put(add(INSTANCE, gInstance));
    return res;
}

static XrResult pollEvent(LxrBuf& r) {
    for (;;) {
        XrEventDataBuffer e{XR_TYPE_EVENT_DATA_BUFFER};
        XrResult res = xr.PollEvent(gInstance, &e);
        if (res != XR_SUCCESS) return res;
        switch ((int)e.type) {
            case XR_TYPE_EVENT_DATA_SESSION_STATE_CHANGED:
                say("session state %d", ((XrEventDataSessionStateChanged*)&e)->state);
                [[fallthrough]];
            case XR_TYPE_EVENT_DATA_REFERENCE_SPACE_CHANGE_PENDING:
            case XR_TYPE_EVENT_DATA_INTERACTION_PROFILE_CHANGED:
            case XR_TYPE_EVENT_DATA_VISIBILITY_MASK_CHANGED_KHR:
            case XR_TYPE_EVENT_DATA_USER_PRESENCE_CHANGED_EXT:
                memcpy((char*)&e + 16, &gSessionId, 8);  // every one of these has its session here
                break;
            case XR_TYPE_EVENT_DATA_EVENTS_LOST:
            case XR_TYPE_EVENT_DATA_INSTANCE_LOSS_PENDING:
            case XR_TYPE_EVENT_DATA_DISPLAY_REFRESH_RATE_CHANGED_FB:
                break;
            default: continue;  // may hold handles this bridge does not know
        }
        e.next = nullptr;
        r.put(e);
        return XR_SUCCESS;
    }
}

static XrResult endFrame(LxrBuf& q) {
    if (find<XrSession>(SESSION, q.get<uint64_t>()) != gSession) return XR_ERROR_HANDLE_INVALID;
    XrFrameEndInfo e{XR_TYPE_FRAME_END_INFO};
    e.displayTime = q.get<XrTime>();
    e.environmentBlendMode = q.get<XrEnvironmentBlendMode>();
    union Layer { XrCompositionLayerProjection p; XrCompositionLayerQuad q; XrCompositionLayerCylinderKHR c; Layer() { memset((void*)this, 0, sizeof *this); } };
    uint32_t n = q.count(4);
    std::vector<Layer> layers(n);
    std::vector<std::vector<XrCompositionLayerProjectionView>> views(n);
    std::vector<XrCompositionLayerBaseHeader*> ptr(n);
    auto image = [](XrSwapchainSubImage& s) {
        auto* c = find<Chain*>(SWAPCHAIN, (uint64_t)s.swapchain);
        s.swapchain = c ? c->h : XR_NULL_HANDLE;
        return c != nullptr;
    };
    for (uint32_t i = 0; i < n; i++) {
        auto t = q.get<XrStructureType>();
        Layer& l = layers[i];
        bool ok = true;
        if (t == XR_TYPE_COMPOSITION_LAYER_PROJECTION) {
            l.p.type = t;
            l.p.layerFlags = q.get<XrCompositionLayerFlags>();
            l.p.space = find<XrSpace>(SPACE, q.get<uint64_t>());
            l.p.viewCount = q.count(sizeof(XrCompositionLayerProjectionView));
            for (uint32_t k = 0; k < l.p.viewCount; k++) {
                views[i].push_back(q.get<XrCompositionLayerProjectionView>());
                views[i].back().next = nullptr;
                ok &= image(views[i].back().subImage);
                {
                    static int shown;
                    auto& w = views[i].back();
                    if (shown < 4 && ++shown)
                        say("submitted view %u: fov left %.3f right %.3f up %.3f down %.3f, rect %d,%d %dx%d layer %u, orientation %.3f %.3f %.3f %.3f", k,
                            w.fov.angleLeft, w.fov.angleRight, w.fov.angleUp, w.fov.angleDown, w.subImage.imageRect.offset.x, w.subImage.imageRect.offset.y,
                            w.subImage.imageRect.extent.width, w.subImage.imageRect.extent.height, w.subImage.imageArrayIndex,
                            w.pose.orientation.x, w.pose.orientation.y, w.pose.orientation.z, w.pose.orientation.w);
                }
            }
            l.p.views = views[i].data();
            ok &= l.p.space != XR_NULL_HANDLE;
        } else if (t == XR_TYPE_COMPOSITION_LAYER_QUAD) {
            l.q = q.get<XrCompositionLayerQuad>();
            l.q.next = nullptr; l.q.space = find<XrSpace>(SPACE, (uint64_t)l.q.space);
            ok = image(l.q.subImage) && l.q.space;
        } else if (t == XR_TYPE_COMPOSITION_LAYER_CYLINDER_KHR) {
            l.c = q.get<XrCompositionLayerCylinderKHR>();
            l.c.next = nullptr; l.c.space = find<XrSpace>(SPACE, (uint64_t)l.c.space);
            ok = image(l.c.subImage) && l.c.space;
        } else return XR_ERROR_LAYER_INVALID;
        if (!ok || q.bad) return XR_ERROR_HANDLE_INVALID;
        ptr[i] = (XrCompositionLayerBaseHeader*)&l;
    }
    e.layerCount = n; e.layers = ptr.data();
    std::lock_guard<std::mutex> l(gQueueLock);
    XrResult res = xr.EndFrame(gSession, &e);
    uint64_t f = ++gFrames;
    static timespec last;
    if (f == 1 || f % 900 == 0 || XR_FAILED(res)) {
        timespec t;
        clock_gettime(CLOCK_MONOTONIC, &t);
        double s = t.tv_sec - last.tv_sec + (t.tv_nsec - last.tv_nsec) / 1e9;
        say("frame %llu: %u layers, result %d, %.1f frames/s", (unsigned long long)f, n, res, f > 1 && s > 0 ? 900 / s : 0.0);
        if (f == 1 || f % 900 == 0) last = t;
    }
    return res;
}

static XrResult serve(int op, LxrBuf& q, LxrBuf& r) {
    if (op == OP_ENUM_EXTENSIONS) {
        PFN_xrEnumerateInstanceExtensionProperties en;
        if (!proc(XR_NULL_HANDLE, "xrEnumerateInstanceExtensionProperties", &en)) return XR_ERROR_RUNTIME_FAILURE;
        uint32_t n = 0;
        XrResult res = en(nullptr, 0, &n, nullptr);
        if (XR_FAILED(res)) return res;
        std::vector<XrExtensionProperties> v(n, {XR_TYPE_EXTENSION_PROPERTIES}), keep;
        if (XR_FAILED(res = en(nullptr, n, &n, v.data()))) return res;
        for (auto& e : v) if (forwarded(e.extensionName)) keep.push_back(e);
        r.put((uint32_t)keep.size());
        r.bytes(keep.data(), keep.size() * sizeof keep[0]);
        return XR_SUCCESS;
    }
    if (op == OP_CREATE_INSTANCE) return createInstance(q, r);
    if (!gInstance) return XR_ERROR_HANDLE_INVALID;

#define SESSION_ARG if (!gSession || find<XrSession>(SESSION, q.get<uint64_t>()) != gSession) return XR_ERROR_HANDLE_INVALID
#define NEED(f) if (!xr.f) return XR_ERROR_FUNCTION_UNSUPPORTED
#define VALID if (q.bad) return XR_ERROR_VALIDATION_FAILURE
    XrResult res;
    switch (op) {
        case OP_DESTROY_INSTANCE: endInstance(); return XR_SUCCESS;
        case OP_INSTANCE_PROPERTIES: {
            XrInstanceProperties p{XR_TYPE_INSTANCE_PROPERTIES};
            res = xr.GetInstanceProperties(gInstance, &p);
            r.put(p);
            return res;
        }
        case OP_POLL_EVENT: return pollEvent(r);
        case OP_GET_SYSTEM: {
            XrSystemGetInfo i{XR_TYPE_SYSTEM_GET_INFO, nullptr, q.get<XrFormFactor>()};
            XrSystemId id = 0;
            if (XR_SUCCEEDED(res = xr.GetSystem(gInstance, &i, &id))) gSystem = id;
            r.put(id);
            return res;
        }
        case OP_SYSTEM_PROPERTIES: {
            struct Bool { XrStructureType type; void* next; XrBool32 on; };
            auto id = q.get<XrSystemId>();
            uint32_t n = q.count(4);
            std::vector<Bool> b(n);
            XrSystemProperties p{XR_TYPE_SYSTEM_PROPERTIES};
            for (uint32_t i = 0; i < n; i++) {
                b[i] = {q.get<XrStructureType>(), i + 1 < n ? &b[i + 1] : nullptr, XR_FALSE};
                if (b[i].type != XR_TYPE_SYSTEM_HAND_TRACKING_PROPERTIES_EXT && b[i].type != XR_TYPE_SYSTEM_EYE_GAZE_INTERACTION_PROPERTIES_EXT &&
                    b[i].type != XR_TYPE_SYSTEM_USER_PRESENCE_PROPERTIES_EXT) return XR_ERROR_VALIDATION_FAILURE;
            }
            p.next = n ? b.data() : nullptr;
            res = xr.GetSystemProperties(gInstance, id, &p);
            r.put(p);
            for (auto& x : b) r.put(x.on);
            return res;
        }
        case OP_ENUM_BLEND_MODES: {
            auto id = q.get<XrSystemId>(); auto t = q.get<XrViewConfigurationType>();
            return list<XrEnvironmentBlendMode>(r, [&](uint32_t c, uint32_t* n, XrEnvironmentBlendMode* v) { return xr.EnumerateEnvironmentBlendModes(gInstance, id, t, c, n, v); });
        }
        case OP_VK_REQUIREMENTS: {
            if (XR_FAILED(res = ensureVulkan())) return res;
            XrGraphicsRequirementsVulkan2KHR g{XR_TYPE_GRAPHICS_REQUIREMENTS_VULKAN2_KHR};
            res = xr.GetVulkanGraphicsRequirements2KHR(gInstance, gSystem, &g);
            VkPhysicalDeviceProperties p;
            vkGetPhysicalDeviceProperties(gPhys, &p);
            r.put(g.minApiVersionSupported); r.put(g.maxApiVersionSupported); r.put(p.vendorID); r.put(p.deviceID);
            return res;
        }
        case OP_CREATE_SESSION: {
            if (gSession) return XR_ERROR_LIMIT_REACHED;
            if (XR_FAILED(res = ensureVulkan())) return res;
            XrGraphicsBindingVulkan2KHR b{XR_TYPE_GRAPHICS_BINDING_VULKAN2_KHR, nullptr, gVkInstance, gPhys, gDev, gFamily, 0};
            XrSessionCreateInfo i{XR_TYPE_SESSION_CREATE_INFO, &b, 0, q.get<XrSystemId>()};
            res = xr.CreateSession(gInstance, &i, &gSession);
            say("session: %d", res);
            if (XR_FAILED(res)) { gSession = XR_NULL_HANDLE; return res; }
            r.put(gSessionId = add(SESSION, gSession));
            return res;
        }
        case OP_DESTROY_SESSION: { SESSION_ARG; endSession(); return XR_SUCCESS; }
        case OP_BEGIN_SESSION: {
            SESSION_ARG;
            XrSessionBeginInfo i{XR_TYPE_SESSION_BEGIN_INFO, nullptr, q.get<XrViewConfigurationType>()};
            return xr.BeginSession(gSession, &i);
        }
        case OP_END_SESSION: { SESSION_ARG; return xr.EndSession(gSession); }
        case OP_REQUEST_EXIT: { SESSION_ARG; return xr.RequestExitSession(gSession); }
        case OP_ENUM_REFERENCE_SPACES: {
            SESSION_ARG;
            return list<XrReferenceSpaceType>(r, [&](uint32_t c, uint32_t* n, XrReferenceSpaceType* v) { return xr.EnumerateReferenceSpaces(gSession, c, n, v); });
        }
        case OP_CREATE_REFERENCE_SPACE: {
            SESSION_ARG;
            XrReferenceSpaceCreateInfo i{XR_TYPE_REFERENCE_SPACE_CREATE_INFO};
            i.referenceSpaceType = q.get<XrReferenceSpaceType>(); i.poseInReferenceSpace = q.get<XrPosef>();
            VALID;
            XrSpace s;
            if (XR_SUCCEEDED(res = xr.CreateReferenceSpace(gSession, &i, &s))) r.put(add(SPACE, s));
            return res;
        }
        case OP_SPACE_BOUNDS: {
            SESSION_ARG;
            XrExtent2Df b{};
            res = xr.GetReferenceSpaceBoundsRect(gSession, q.get<XrReferenceSpaceType>(), &b);
            r.put(b);
            return res;
        }
        case OP_CREATE_ACTION_SPACE: {
            SESSION_ARG;
            XrActionSpaceCreateInfo i{XR_TYPE_ACTION_SPACE_CREATE_INFO};
            i.action = find<XrAction>(ACTION, q.get<uint64_t>()); i.subactionPath = q.get<XrPath>(); i.poseInActionSpace = q.get<XrPosef>();
            VALID;
            XrSpace s;
            if (XR_SUCCEEDED(res = xr.CreateActionSpace(gSession, &i, &s))) r.put(add(SPACE, s));
            return res;
        }
        case OP_DESTROY_SPACE: {
            auto s = drop<XrSpace>(SPACE, q.get<uint64_t>());
            return s ? xr.DestroySpace(s) : XR_ERROR_HANDLE_INVALID;
        }
        case OP_LOCATE_SPACES: {
            auto base = find<XrSpace>(SPACE, q.get<uint64_t>());
            auto t = q.get<XrTime>();
            res = XR_SUCCESS;
            for (uint32_t n = q.count(8); n; n--) {
                XrSpaceVelocity v{XR_TYPE_SPACE_VELOCITY};
                XrSpaceLocation l{XR_TYPE_SPACE_LOCATION, &v};
                auto s = find<XrSpace>(SPACE, q.get<uint64_t>());
                if (!s || !base) return XR_ERROR_HANDLE_INVALID;
                if (XR_FAILED(res = xr.LocateSpace(s, base, t, &l))) return res;
                r.put(l.locationFlags); r.put(l.pose); r.put(v.velocityFlags); r.put(v.linearVelocity); r.put(v.angularVelocity);
            }
            return res;
        }
        case OP_ENUM_VIEW_CONFIGS: {
            auto id = q.get<XrSystemId>();
            return list<XrViewConfigurationType>(r, [&](uint32_t c, uint32_t* n, XrViewConfigurationType* v) { return xr.EnumerateViewConfigurations(gInstance, id, c, n, v); });
        }
        case OP_VIEW_CONFIG_PROPERTIES: {
            auto id = q.get<XrSystemId>();
            XrViewConfigurationProperties p{XR_TYPE_VIEW_CONFIGURATION_PROPERTIES};
            res = xr.GetViewConfigurationProperties(gInstance, id, q.get<XrViewConfigurationType>(), &p);
            r.put(p.fovMutable);
            return res;
        }
        case OP_ENUM_VIEW_CONFIG_VIEWS: {
            auto id = q.get<XrSystemId>(); auto t = q.get<XrViewConfigurationType>();
            return list<XrViewConfigurationView>(r, [&](uint32_t c, uint32_t* n, XrViewConfigurationView* v) { return xr.EnumerateViewConfigurationViews(gInstance, id, t, c, n, v); },
                                                 {XR_TYPE_VIEW_CONFIGURATION_VIEW});
        }
        case OP_ENUM_FORMATS: {
            SESSION_ARG;
            uint32_t n = 0;
            if (XR_FAILED(res = xr.EnumerateSwapchainFormats(gSession, 0, &n, nullptr))) return res;
            std::vector<int64_t> v(n), keep;
            if (XR_FAILED(res = xr.EnumerateSwapchainFormats(gSession, n, &n, v.data()))) return res;
            for (auto f : v) if (lxrTexelSize(f)) keep.push_back(f);
            r.put((uint32_t)keep.size());
            r.bytes(keep.data(), keep.size() * 8);
            return XR_SUCCESS;
        }
        case OP_CREATE_SWAPCHAIN: {
            SESSION_ARG;
            auto i = q.get<XrSwapchainCreateInfo>();
            VALID;
            if (!lxrTexelSize(i.format) || i.sampleCount != 1 || !i.width || !i.height || i.width > 16384 || i.height > 16384 || !i.arraySize || i.arraySize > 16 ||
                (i.faceCount != 1 && i.faceCount != 6) || !i.mipCount || i.mipCount > 15) return XR_ERROR_VALIDATION_FAILURE;
            i.next = nullptr;
            i.usageFlags |= XR_SWAPCHAIN_USAGE_TRANSFER_DST_BIT | XR_SWAPCHAIN_USAGE_COLOR_ATTACHMENT_BIT;
            auto* c = new Chain{};
            c->ci = i; c->layers = i.arraySize * i.faceCount;
            std::unique_lock<std::mutex> l(gQueueLock);
            res = xr.CreateSwapchain(gSession, &i, &c->h);
            l.unlock();
            if (XR_FAILED(res)) { delete c; return res; }
            uint32_t n = 0;
            xr.EnumerateSwapchainImages(c->h, 0, &n, nullptr);
            std::vector<XrSwapchainImageVulkan2KHR> v(n, {XR_TYPE_SWAPCHAIN_IMAGE_VULKAN2_KHR});
            xr.EnumerateSwapchainImages(c->h, n, &n, (XrSwapchainImageBaseHeader*)v.data());
            for (auto& x : v) c->image.push_back(x.image);
            say("swapchain %ux%u, %u layers, format %lld, %u images", i.width, i.height, c->layers, (long long)i.format, n);
            r.put(add(SWAPCHAIN, c)); r.put(n);
            return XR_SUCCESS;
        }
        case OP_ATTACH_BUFFERS: {
            auto* c = find<Chain*>(SWAPCHAIN, q.get<uint64_t>());
            return c && attach(c, q.get<uint64_t>(), q) ? XR_SUCCESS : XR_ERROR_RUNTIME_FAILURE;
        }
        case OP_DESTROY_SWAPCHAIN: {
            auto* c = drop<Chain*>(SWAPCHAIN, q.get<uint64_t>());
            if (!c) return XR_ERROR_HANDLE_INVALID;
            freeChain(c);
            return XR_SUCCESS;
        }
        case OP_ACQUIRE_IMAGE: case OP_WAIT_IMAGE: case OP_RELEASE_IMAGE: {
            auto* c = find<Chain*>(SWAPCHAIN, q.get<uint64_t>());
            if (!c) return XR_ERROR_HANDLE_INVALID;
            if (op == OP_RELEASE_IMAGE) return release(c, q.get<uint32_t>(), q);
            if (op == OP_WAIT_IMAGE) {
                XrSwapchainImageWaitInfo i{XR_TYPE_SWAPCHAIN_IMAGE_WAIT_INFO, nullptr, q.get<XrDuration>()};
                return xr.WaitSwapchainImage(c->h, &i);
            }
            uint32_t i = 0;
            std::lock_guard<std::mutex> l(gQueueLock);
            res = xr.AcquireSwapchainImage(c->h, nullptr, &i);
            r.put(i);
            return res;
        }
        case OP_WAIT_FRAME: {
            SESSION_ARG;
            XrFrameState f{XR_TYPE_FRAME_STATE};
            res = xr.WaitFrame(gSession, nullptr, &f);
            r.put(f.predictedDisplayTime); r.put(f.predictedDisplayPeriod); r.put(f.shouldRender);
            return res;
        }
        case OP_BEGIN_FRAME: { SESSION_ARG; std::lock_guard<std::mutex> l(gQueueLock); return xr.BeginFrame(gSession, nullptr); }
        case OP_END_FRAME: return endFrame(q);
        case OP_LOCATE_VIEWS: {
            SESSION_ARG;
            XrViewLocateInfo i{XR_TYPE_VIEW_LOCATE_INFO};
            i.viewConfigurationType = q.get<XrViewConfigurationType>(); i.displayTime = q.get<XrTime>(); i.space = find<XrSpace>(SPACE, q.get<uint64_t>());
            XrViewState s{XR_TYPE_VIEW_STATE};
            std::vector<XrView> v(4, {XR_TYPE_VIEW});
            uint32_t n = 0;
            if (XR_FAILED(res = xr.LocateViews(gSession, &i, &s, v.size(), &n, v.data()))) return res;
            r.put(s.viewStateFlags); r.put(n);
            for (uint32_t k = 0; k < n; k++) { r.put(v[k].pose); r.put(v[k].fov); }
            static int shown;
            for (uint32_t k = 0; k < n && shown < 4; k++, shown++)
                say("located view %u: fov left %.3f right %.3f up %.3f down %.3f, orientation %.3f %.3f %.3f %.3f", k, v[k].fov.angleLeft, v[k].fov.angleRight,
                    v[k].fov.angleUp, v[k].fov.angleDown, v[k].pose.orientation.x, v[k].pose.orientation.y, v[k].pose.orientation.z, v[k].pose.orientation.w);
            return res;
        }
        case OP_STRING_TO_PATH: {
            char s[XR_MAX_PATH_LENGTH];
            if (!q.text(s, sizeof s)) return XR_ERROR_PATH_FORMAT_INVALID;
            XrPath p = 0;
            res = xr.StringToPath(gInstance, s, &p);
            r.put(p);
            return res;
        }
        case OP_PATH_TO_STRING: {
            auto p = q.get<XrPath>();
            return text(r, [&](uint32_t c, uint32_t* n, char* o) { return xr.PathToString(gInstance, p, c, n, o); });
        }
        case OP_CREATE_ACTION_SET: {
            XrActionSetCreateInfo i{XR_TYPE_ACTION_SET_CREATE_INFO};
            q.text(i.actionSetName, sizeof i.actionSetName); q.text(i.localizedActionSetName, sizeof i.localizedActionSetName);
            i.priority = q.get<uint32_t>();
            VALID;
            XrActionSet s;
            if (XR_SUCCEEDED(res = xr.CreateActionSet(gInstance, &i, &s))) r.put(add(ACTION_SET, s));
            return res;
        }
        case OP_DESTROY_ACTION_SET: {
            auto s = drop<XrActionSet>(ACTION_SET, q.get<uint64_t>());
            return s ? xr.DestroyActionSet(s) : XR_ERROR_HANDLE_INVALID;
        }
        case OP_CREATE_ACTION: {
            auto set = find<XrActionSet>(ACTION_SET, q.get<uint64_t>());
            XrActionCreateInfo i{XR_TYPE_ACTION_CREATE_INFO};
            q.text(i.actionName, sizeof i.actionName); q.text(i.localizedActionName, sizeof i.localizedActionName);
            i.actionType = q.get<XrActionType>();
            std::vector<XrPath> p(q.count(8));
            for (auto& x : p) x = q.get<XrPath>();
            VALID;
            if (!set) return XR_ERROR_HANDLE_INVALID;
            i.countSubactionPaths = p.size(); i.subactionPaths = p.data();
            XrAction a;
            if (XR_SUCCEEDED(res = xr.CreateAction(set, &i, &a))) r.put(add(ACTION, a));
            return res;
        }
        case OP_DESTROY_ACTION: {
            auto a = drop<XrAction>(ACTION, q.get<uint64_t>());
            return a ? xr.DestroyAction(a) : XR_ERROR_HANDLE_INVALID;
        }
        case OP_SUGGEST_BINDINGS: {
            XrInteractionProfileSuggestedBinding s{XR_TYPE_INTERACTION_PROFILE_SUGGESTED_BINDING};
            s.interactionProfile = q.get<XrPath>();
            std::vector<XrActionSuggestedBinding> b(q.count(16));
            for (auto& x : b) { x.action = find<XrAction>(ACTION, q.get<uint64_t>()); x.binding = q.get<XrPath>(); }
            VALID;
            s.countSuggestedBindings = b.size(); s.suggestedBindings = b.data();
            res = xr.SuggestInteractionProfileBindings(gInstance, &s);
            text(r, [&](uint32_t c, uint32_t* n, char* o) { return xr.PathToString(gInstance, s.interactionProfile, c, n, o); });
            return res;
        }
        case OP_ATTACH_ACTION_SETS: {
            SESSION_ARG;
            std::vector<XrActionSet> v(q.count(8));
            for (auto& x : v) x = find<XrActionSet>(ACTION_SET, q.get<uint64_t>());
            XrSessionActionSetsAttachInfo i{XR_TYPE_SESSION_ACTION_SETS_ATTACH_INFO, nullptr, (uint32_t)v.size(), v.data()};
            return xr.AttachSessionActionSets(gSession, &i);
        }
        case OP_CURRENT_PROFILE: {
            SESSION_ARG;
            XrInteractionProfileState s{XR_TYPE_INTERACTION_PROFILE_STATE};
            res = xr.GetCurrentInteractionProfile(gSession, q.get<XrPath>(), &s);
            r.put(s.interactionProfile);
            return res;
        }
        case OP_ACTION_STATE: {
            SESSION_ARG;
            XrActionStateGetInfo i{XR_TYPE_ACTION_STATE_GET_INFO};
            i.action = find<XrAction>(ACTION, q.get<uint64_t>()); i.subactionPath = q.get<XrPath>();
            switch (q.get<XrStructureType>()) {
#define STATE(T, S) case T: { S s{T}; res = xr.Get##S##_(gSession, &i, &s); r.put(s); return res; }
#define GetXrActionStateBoolean_ GetActionStateBoolean
#define GetXrActionStateFloat_ GetActionStateFloat
#define GetXrActionStateVector2f_ GetActionStateVector2f
#define GetXrActionStatePose_ GetActionStatePose
                STATE(XR_TYPE_ACTION_STATE_BOOLEAN, XrActionStateBoolean)
                STATE(XR_TYPE_ACTION_STATE_FLOAT, XrActionStateFloat)
                STATE(XR_TYPE_ACTION_STATE_VECTOR2F, XrActionStateVector2f)
                STATE(XR_TYPE_ACTION_STATE_POSE, XrActionStatePose)
#undef STATE
                default: return XR_ERROR_VALIDATION_FAILURE;
            }
        }
        case OP_SYNC_ACTIONS: {
            SESSION_ARG;
            std::vector<XrActiveActionSet> v(q.count(16));
            for (auto& x : v) { x.actionSet = find<XrActionSet>(ACTION_SET, q.get<uint64_t>()); x.subactionPath = q.get<XrPath>(); }
            XrActionsSyncInfo i{XR_TYPE_ACTIONS_SYNC_INFO, nullptr, (uint32_t)v.size(), v.data()};
            return xr.SyncActions(gSession, &i);
        }
        case OP_BOUND_SOURCES: {
            SESSION_ARG;
            XrBoundSourcesForActionEnumerateInfo i{XR_TYPE_BOUND_SOURCES_FOR_ACTION_ENUMERATE_INFO, nullptr, find<XrAction>(ACTION, q.get<uint64_t>())};
            return list<XrPath>(r, [&](uint32_t c, uint32_t* n, XrPath* v) { return xr.EnumerateBoundSourcesForAction(gSession, &i, c, n, v); });
        }
        case OP_SOURCE_NAME: {
            SESSION_ARG;
            XrInputSourceLocalizedNameGetInfo i{XR_TYPE_INPUT_SOURCE_LOCALIZED_NAME_GET_INFO};
            i.sourcePath = q.get<XrPath>(); i.whichComponents = q.get<XrInputSourceLocalizedNameFlags>();
            return text(r, [&](uint32_t c, uint32_t* n, char* o) { return xr.GetInputSourceLocalizedName(gSession, &i, c, n, o); });
        }
        case OP_APPLY_HAPTIC: case OP_STOP_HAPTIC: {
            SESSION_ARG;
            XrHapticActionInfo i{XR_TYPE_HAPTIC_ACTION_INFO};
            i.action = find<XrAction>(ACTION, q.get<uint64_t>()); i.subactionPath = q.get<XrPath>();
            if (op == OP_STOP_HAPTIC) return xr.StopHapticFeedback(gSession, &i);
            XrHapticVibration v{XR_TYPE_HAPTIC_VIBRATION};
            v.duration = q.get<XrDuration>(); v.frequency = q.get<float>(); v.amplitude = q.get<float>();
            return xr.ApplyHapticFeedback(gSession, &i, (XrHapticBaseHeader*)&v);
        }
        case OP_VISIBILITY_MASK: {
            SESSION_ARG; NEED(GetVisibilityMaskKHR);
            auto t = q.get<XrViewConfigurationType>(); auto view = q.get<uint32_t>(); auto kind = q.get<XrVisibilityMaskTypeKHR>();
            XrVisibilityMaskKHR m{XR_TYPE_VISIBILITY_MASK_KHR};
            if (XR_FAILED(res = xr.GetVisibilityMaskKHR(gSession, t, view, kind, &m))) return res;
            std::vector<XrVector2f> v(m.vertexCapacityInput = m.vertexCountOutput);
            std::vector<uint32_t> x(m.indexCapacityInput = m.indexCountOutput);
            m.vertices = v.data(); m.indices = x.data();
            if (!v.empty() && XR_FAILED(res = xr.GetVisibilityMaskKHR(gSession, t, view, kind, &m))) return res;
            r.put((uint32_t)v.size()); r.bytes(v.data(), v.size() * sizeof v[0]);
            r.put((uint32_t)x.size()); r.bytes(x.data(), x.size() * sizeof x[0]);
            return res;
        }
        case OP_CONVERT_TIME: {
            NEED(ConvertTimespecTimeToTimeKHR); NEED(ConvertTimeToTimespecTimeKHR);
            bool toTimespec = q.get<uint32_t>();
            int64_t v = q.get<int64_t>();
            timespec t{};
            if (toTimespec) { res = xr.ConvertTimeToTimespecTimeKHR(gInstance, v, &t); v = t.tv_sec * 1000000000ll + t.tv_nsec; }
            else { t.tv_sec = v / 1000000000; t.tv_nsec = v % 1000000000; res = xr.ConvertTimespecTimeToTimeKHR(gInstance, &t, &v); }
            r.put(v);
            return res;
        }
        case OP_ENUM_REFRESH_RATES: {
            SESSION_ARG; NEED(EnumerateDisplayRefreshRatesFB);
            return list<float>(r, [&](uint32_t c, uint32_t* n, float* v) { return xr.EnumerateDisplayRefreshRatesFB(gSession, c, n, v); });
        }
        case OP_GET_REFRESH_RATE: {
            SESSION_ARG; NEED(GetDisplayRefreshRateFB);
            float f = 0;
            res = xr.GetDisplayRefreshRateFB(gSession, &f);
            r.put(f);
            return res;
        }
        case OP_REQUEST_REFRESH_RATE: { SESSION_ARG; NEED(RequestDisplayRefreshRateFB); return xr.RequestDisplayRefreshRateFB(gSession, q.get<float>()); }
        case OP_CREATE_HAND_TRACKER: {
            SESSION_ARG; NEED(CreateHandTrackerEXT);
            XrHandTrackerCreateInfoEXT i{XR_TYPE_HAND_TRACKER_CREATE_INFO_EXT};
            i.hand = q.get<XrHandEXT>(); i.handJointSet = q.get<XrHandJointSetEXT>();
            XrHandTrackerEXT t;
            if (XR_SUCCEEDED(res = xr.CreateHandTrackerEXT(gSession, &i, &t))) r.put(add(HAND, t));
            return res;
        }
        case OP_DESTROY_HAND_TRACKER: {
            auto t = drop<XrHandTrackerEXT>(HAND, q.get<uint64_t>());
            return t ? xr.DestroyHandTrackerEXT(t) : XR_ERROR_HANDLE_INVALID;
        }
        case OP_LOCATE_HAND: {
            auto t = find<XrHandTrackerEXT>(HAND, q.get<uint64_t>());
            XrHandJointsLocateInfoEXT i{XR_TYPE_HAND_JOINTS_LOCATE_INFO_EXT};
            i.baseSpace = find<XrSpace>(SPACE, q.get<uint64_t>()); i.time = q.get<XrTime>();
            if (!t || !i.baseSpace) return XR_ERROR_HANDLE_INVALID;
            XrHandJointLocationEXT l[XR_HAND_JOINT_COUNT_EXT] = {};
            XrHandJointVelocityEXT s[XR_HAND_JOINT_COUNT_EXT] = {};
            XrHandJointVelocitiesEXT v{XR_TYPE_HAND_JOINT_VELOCITIES_EXT, nullptr, XR_HAND_JOINT_COUNT_EXT, s};
            XrHandJointLocationsEXT o{XR_TYPE_HAND_JOINT_LOCATIONS_EXT, &v, XR_FALSE, XR_HAND_JOINT_COUNT_EXT, l};
            res = xr.LocateHandJointsEXT(t, &i, &o);
            r.put(o.isActive);
            for (int k = 0; k < XR_HAND_JOINT_COUNT_EXT; k++) { r.put(l[k]); r.put(s[k]); }
            return res;
        }
    }
    say("unknown call %d", op);
    return XR_ERROR_FUNCTION_UNSUPPORTED;
}

// Leaving: SteamVR's processes share locks in shared memory with this one, and
// its compositor aborts if a client dies while holding one. So no thread may be
// inside a runtime call when this process ends, however it is asked to end.
static std::atomic<bool> gLeaving{false};
static std::atomic<int> gInside{0};

static void channel(int s) {
    LxrBuf q;
    int32_t op;
    while (lxrRecv(s, &op, q)) {
        LxrBuf r;
        gInside++;  // before the check, so leave() either sees this call or stops it
        XrResult res = gLeaving ? XR_ERROR_INSTANCE_LOST : serve(op, q, r);
        gInside--;
        if (!lxrSend(s, res, r)) break;
    }
    close(s);
}

[[noreturn]] static void leave(const char* why) {
    if (gLeaving.exchange(true)) for (;;) pause();  // another thread is already leaving
    say("%s; leaving SteamVR", why);
    for (int i = 0; gInside && i < 3000; i++) usleep(1000);
    if (gInside) say("a call to the runtime did not return; leaving without it");
    else if (gInstance) endInstance();
    say("done");
    _exit(0);
}

static int worker(int control) {
    // SIGTERM (Lepton stopping, or the launcher dying) is taken by one thread
    // instead of ending the process inside a runtime call.
    sigset_t term;
    sigemptyset(&term);
    sigaddset(&term, SIGTERM); sigaddset(&term, SIGINT); sigaddset(&term, SIGHUP);
    pthread_sigmask(SIG_BLOCK, &term, nullptr);
    std::thread([term] { int n; sigwait(&term, &n); leave("asked to stop"); }).detach();

    LxrBuf q, r;
    int32_t op;
    if (!lxrRecv(control, &op, q) || op != OP_HELLO) return 1;
    bool same = q.get<uint32_t>() == LXR_PROTOCOL, ok = same && loadRuntime();
    if (!same) say("the Android runtime speaks another protocol version");
    if (!lxrSend(control, ok ? 0 : -1, r) || !ok) return 1;
    say("an Android app connected");
    while (lxrRecv(control, &op, q))
        if (op == OP_CHANNEL && q.nfd == 1) std::thread(channel, q.takeFd(0)).detach();
    leave("the Android app left");
}

int main(int argc, char** argv) {
    if (argc != 2) { fprintf(stderr, "usage: %s SOCKET\n", argv[0]); return 2; }
    if (getenv("LEPTON_XR_CHECK")) return loadRuntime() ? 0 : 1;
    prctl(PR_SET_PDEATHSIG, SIGTERM);  // ends with the launcher that started it
    signal(SIGCHLD, SIG_IGN);
    sockaddr_un a{};
    a.sun_family = AF_UNIX;
    if (strlen(argv[1]) >= sizeof a.sun_path) { say("socket path too long"); return 1; }
    strcpy(a.sun_path, argv[1]);
    unlink(a.sun_path);
    umask(0177);
    int s = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (s < 0 || bind(s, (sockaddr*)&a, sizeof a) || listen(s, 8)) { say("%s: %s", a.sun_path, strerror(errno)); return 1; }
    umask(022);
    if (getenv("LEPTON_XR_SNAPSHOTS")) gSnap = a.sun_path;
    say("waiting on %s", a.sun_path);
    for (;;) {
        int c = accept4(s, nullptr, nullptr, SOCK_CLOEXEC);
        if (c < 0) continue;
        if (!fork()) {
            close(s);
            prctl(PR_SET_PDEATHSIG, SIGTERM);
            _exit(worker(c));
        }
        close(c);
    }
}
