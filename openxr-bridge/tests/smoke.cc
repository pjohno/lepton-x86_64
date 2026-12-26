// SPDX-License-Identifier: MIT
// Minimal OpenXR app: runs N frames of a plain colour (left eye blue, right eye
// green) through a runtime library, and checks calls apps commonly make.
//   smoke RUNTIME.so [SECONDS]
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <vector>
#include <string>
#include <vulkan/vulkan.h>
#define XR_USE_GRAPHICS_API_VULKAN
#include <openxr/openxr.h>
#include <openxr/openxr_platform.h>
#include <openxr/openxr_loader_negotiation.h>
static PFN_xrGetInstanceProcAddr gipa;
static XrInstance inst;
#define P(n) ([]{ PFN_##n f = nullptr; gipa(inst, #n, (PFN_xrVoidFunction*)&f); if (!f) { printf("FAIL no " #n "\n"); exit(1); } return f; }())
#define OK(x) do { XrResult r = (x); if (XR_FAILED(r)) { printf("FAIL line %d: %s = %d\n", __LINE__, #x, r); exit(1); } } while (0)
#define VK(x) do { VkResult r = (x); if (r) { printf("FAIL line %d: %s = %d\n", __LINE__, #x, r); exit(1); } } while (0)
static double now() { timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }
int main(int argc, char** argv) {
    setvbuf(stdout, nullptr, _IONBF, 0);
    double seconds = argc > 2 ? atof(argv[2]) : 5;
    void* h = dlopen(argv[1], RTLD_NOW);
    if (!h) { printf("FAIL %s\n", dlerror()); return 1; }
    XrNegotiateLoaderInfo li{XR_LOADER_INTERFACE_STRUCT_LOADER_INFO, 1, sizeof li, 1, 1, XR_MAKE_VERSION(1,0,0), XR_MAKE_VERSION(1,0x3ff,0xfff)};
    XrNegotiateRuntimeRequest rr{XR_LOADER_INTERFACE_STRUCT_RUNTIME_REQUEST, 1, sizeof rr, 0, 0, nullptr};
    OK(((PFN_xrNegotiateLoaderRuntimeInterface)dlsym(h, "xrNegotiateLoaderRuntimeInterface"))(&li, &rr));
    gipa = rr.getInstanceProcAddr;
    uint32_t n = 0;
    OK(P(xrEnumerateInstanceExtensionProperties)(nullptr, 0, &n, nullptr));
    std::vector<XrExtensionProperties> ex(n, {XR_TYPE_EXTENSION_PROPERTIES});
    OK(P(xrEnumerateInstanceExtensionProperties)(nullptr, n, &n, ex.data()));
    printf("extensions:"); for (auto& e : ex) printf(" %s", e.extensionName); printf("\n");
    const char* want[] = {"XR_KHR_vulkan_enable2"};
    XrInstanceCreateInfo ci{XR_TYPE_INSTANCE_CREATE_INFO};
    strcpy(ci.applicationInfo.applicationName, "Lepton VR smoke test"); ci.applicationInfo.apiVersion = XR_MAKE_VERSION(1,0,34);
    ci.enabledExtensionCount = 1; ci.enabledExtensionNames = want;
    OK(P(xrCreateInstance)(&ci, &inst));
    XrInstanceProperties ip{XR_TYPE_INSTANCE_PROPERTIES};
    OK(P(xrGetInstanceProperties)(inst, &ip)); printf("runtime: %s\n", ip.runtimeName);
    XrSystemGetInfo sg{XR_TYPE_SYSTEM_GET_INFO, nullptr, XR_FORM_FACTOR_HEAD_MOUNTED_DISPLAY}; XrSystemId sys;
    OK(P(xrGetSystem)(inst, &sg, &sys));
    XrSystemProperties sp{XR_TYPE_SYSTEM_PROPERTIES}; OK(P(xrGetSystemProperties)(inst, sys, &sp)); printf("system: %s\n", sp.systemName);
    XrViewConfigurationView vc[2] = {{XR_TYPE_VIEW_CONFIGURATION_VIEW}, {XR_TYPE_VIEW_CONFIGURATION_VIEW}};
    OK(P(xrEnumerateViewConfigurationViews)(inst, sys, XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO, 2, &n, vc));
    XrGraphicsRequirementsVulkan2KHR gr{XR_TYPE_GRAPHICS_REQUIREMENTS_VULKAN2_KHR}; OK(P(xrGetVulkanGraphicsRequirements2KHR)(inst, sys, &gr));
    VkApplicationInfo ai{VK_STRUCTURE_TYPE_APPLICATION_INFO, nullptr, "smoke", 1, "", 1, VK_API_VERSION_1_1};
    VkInstanceCreateInfo ii{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, nullptr, 0, &ai}; VkResult vr; VkInstance vi; VkPhysicalDevice pd; VkDevice dev; VkQueue queue;
    XrVulkanInstanceCreateInfoKHR xi{XR_TYPE_VULKAN_INSTANCE_CREATE_INFO_KHR, nullptr, sys, 0, vkGetInstanceProcAddr, &ii};
    OK(P(xrCreateVulkanInstanceKHR)(inst, &xi, &vi, &vr)); VK(vr);
    XrVulkanGraphicsDeviceGetInfoKHR gd{XR_TYPE_VULKAN_GRAPHICS_DEVICE_GET_INFO_KHR, nullptr, sys, vi}; OK(P(xrGetVulkanGraphicsDevice2KHR)(inst, &gd, &pd));
    float one = 1; VkDeviceQueueCreateInfo qi{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO, nullptr, 0, 0, 1, &one};
    VkDeviceCreateInfo di{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, nullptr, 0, 1, &qi};
    XrVulkanDeviceCreateInfoKHR xd{XR_TYPE_VULKAN_DEVICE_CREATE_INFO_KHR, nullptr, sys, 0, vkGetInstanceProcAddr, pd, &di};
    OK(P(xrCreateVulkanDeviceKHR)(inst, &xd, &dev, &vr)); VK(vr); vkGetDeviceQueue(dev, 0, 0, &queue);
    XrGraphicsBindingVulkan2KHR gb{XR_TYPE_GRAPHICS_BINDING_VULKAN2_KHR, nullptr, vi, pd, dev, 0, 0};
    XrSessionCreateInfo sc{XR_TYPE_SESSION_CREATE_INFO, &gb, 0, sys}; XrSession s; OK(P(xrCreateSession)(inst, &sc, &s));
    // Input: one pose and one trigger, on the Touch profile Quest apps use.
    auto path = [&](const char* t) { XrPath p; OK(P(xrStringToPath)(inst, t, &p)); return p; };
    XrActionSetCreateInfo as{XR_TYPE_ACTION_SET_CREATE_INFO}; strcpy(as.actionSetName, "smoke"); strcpy(as.localizedActionSetName, "Smoke"); XrActionSet set; OK(P(xrCreateActionSet)(inst, &as, &set));
    XrPath hands[2] = {path("/user/hand/left"), path("/user/hand/right")};
    XrActionCreateInfo ac{XR_TYPE_ACTION_CREATE_INFO}; strcpy(ac.actionName, "grip"); strcpy(ac.localizedActionName, "Grip"); ac.actionType = XR_ACTION_TYPE_POSE_INPUT; ac.countSubactionPaths = 2; ac.subactionPaths = hands;
    XrAction pose, trig; OK(P(xrCreateAction)(set, &ac, &pose)); strcpy(ac.actionName, "trigger"); strcpy(ac.localizedActionName, "Trigger"); ac.actionType = XR_ACTION_TYPE_FLOAT_INPUT; OK(P(xrCreateAction)(set, &ac, &trig));
    XrActionSuggestedBinding sb[] = {{pose, path("/user/hand/left/input/grip/pose")}, {pose, path("/user/hand/right/input/grip/pose")}, {trig, path("/user/hand/left/input/trigger/value")}, {trig, path("/user/hand/right/input/trigger/value")}};
    XrInteractionProfileSuggestedBinding ps{XR_TYPE_INTERACTION_PROFILE_SUGGESTED_BINDING, nullptr, path("/interaction_profiles/oculus/touch_controller"), 4, sb}; OK(P(xrSuggestInteractionProfileBindings)(inst, &ps));
    XrSessionActionSetsAttachInfo at{XR_TYPE_SESSION_ACTION_SETS_ATTACH_INFO, nullptr, 1, &set}; OK(P(xrAttachSessionActionSets)(s, &at));
    XrSpace hand[2]; for (int i = 0; i < 2; i++) { XrActionSpaceCreateInfo c{XR_TYPE_ACTION_SPACE_CREATE_INFO, nullptr, pose, hands[i], {{0,0,0,1},{0,0,0}}}; OK(P(xrCreateActionSpace)(s, &c, &hand[i])); }
    XrReferenceSpaceCreateInfo rs{XR_TYPE_REFERENCE_SPACE_CREATE_INFO, nullptr, XR_REFERENCE_SPACE_TYPE_LOCAL, {{0,0,0,1},{0,0,0}}}; XrSpace local; OK(P(xrCreateReferenceSpace)(s, &rs, &local));
    OK(P(xrEnumerateSwapchainFormats)(s, 0, &n, nullptr)); std::vector<int64_t> f(n); OK(P(xrEnumerateSwapchainFormats)(s, n, &n, f.data())); printf("formats:"); for (auto x : f) printf(" %lld", (long long)x); printf("\n");
    uint32_t w = vc[0].recommendedImageRectWidth, hh = vc[0].recommendedImageRectHeight;
    XrSwapchainCreateInfo si{XR_TYPE_SWAPCHAIN_CREATE_INFO, nullptr, 0, XR_SWAPCHAIN_USAGE_COLOR_ATTACHMENT_BIT | XR_SWAPCHAIN_USAGE_TRANSFER_DST_BIT, VK_FORMAT_R8G8B8A8_SRGB, 1, w, hh, 1, 2, 1};
    XrSwapchain sw; OK(P(xrCreateSwapchain)(s, &si, &sw)); XrSwapchainImageVulkan2KHR im[8]; for (auto& x : im) x = {XR_TYPE_SWAPCHAIN_IMAGE_VULKAN2_KHR};
    OK(P(xrEnumerateSwapchainImages)(sw, 8, &n, (XrSwapchainImageBaseHeader*)im)); printf("swapchain %ux%u x2, %u images\n", w, hh, n);
    VkCommandPool pool; VkCommandPoolCreateInfo pi{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, nullptr, VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT, 0}; VK(vkCreateCommandPool(dev, &pi, nullptr, &pool));
    VkCommandBuffer cb; VkCommandBufferAllocateInfo ca{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, nullptr, pool, VK_COMMAND_BUFFER_LEVEL_PRIMARY, 1}; VK(vkAllocateCommandBuffers(dev, &ca, &cb));
    bool running = false, exiting = false; int frames = 0, rendered = 0, state = 0, handsSeen = 0; double t0 = now(), first = 0, last = 0;
    while (!exiting && now() - t0 < seconds + 10) {
        if (first && now() - first > seconds) { if (running) P(xrRequestExitSession)(s); first = 1e18; }
        for (XrEventDataBuffer e{XR_TYPE_EVENT_DATA_BUFFER}; P(xrPollEvent)(inst, &e) == XR_SUCCESS; e = {XR_TYPE_EVENT_DATA_BUFFER}) {
            if (e.type != XR_TYPE_EVENT_DATA_SESSION_STATE_CHANGED) continue;
            auto* c = (XrEventDataSessionStateChanged*)&e; state = c->state;
            if (c->session != s) { printf("FAIL wrong session in event\n"); return 1; }
            if (state == XR_SESSION_STATE_READY) { XrSessionBeginInfo b{XR_TYPE_SESSION_BEGIN_INFO, nullptr, XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO}; OK(P(xrBeginSession)(s, &b)); running = true; }
            if (state == XR_SESSION_STATE_STOPPING) { OK(P(xrEndSession)(s)); running = false; }
            if (state >= XR_SESSION_STATE_LOSS_PENDING) exiting = true;
        }
        if (!running) { usleep(5000); continue; }
        XrFrameState fs{XR_TYPE_FRAME_STATE}; OK(P(xrWaitFrame)(s, nullptr, &fs)); OK(P(xrBeginFrame)(s, nullptr));
        if (!first) first = now();
        last = now(); frames++;
        XrActiveActionSet aa{set, 0}; XrActionsSyncInfo sy{XR_TYPE_ACTIONS_SYNC_INFO, nullptr, 1, &aa};
        if (P(xrSyncActions)(s, &sy) == XR_SUCCESS) for (int i = 0; i < 2; i++) { XrSpaceLocation l{XR_TYPE_SPACE_LOCATION}; OK(P(xrLocateSpace)(hand[i], local, fs.predictedDisplayTime, &l)); if (l.locationFlags & XR_SPACE_LOCATION_POSITION_VALID_BIT) handsSeen |= 1 << i; }
        XrView v[2] = {{XR_TYPE_VIEW}, {XR_TYPE_VIEW}}; XrViewState vs{XR_TYPE_VIEW_STATE}; XrViewLocateInfo vl{XR_TYPE_VIEW_LOCATE_INFO, nullptr, XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO, fs.predictedDisplayTime, local};
        OK(P(xrLocateViews)(s, &vl, &vs, 2, &n, v));
        XrCompositionLayerProjectionView pv[2]; XrCompositionLayerProjection pl{XR_TYPE_COMPOSITION_LAYER_PROJECTION, nullptr, 0, local, 2, pv}; const XrCompositionLayerBaseHeader* ls[] = {(XrCompositionLayerBaseHeader*)&pl};
        if (fs.shouldRender) {
            uint32_t i; OK(P(xrAcquireSwapchainImage)(sw, nullptr, &i)); XrSwapchainImageWaitInfo wi{XR_TYPE_SWAPCHAIN_IMAGE_WAIT_INFO, nullptr, XR_INFINITE_DURATION}; OK(P(xrWaitSwapchainImage)(sw, &wi));
            VK(vkQueueWaitIdle(queue)); VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO}; VK(vkBeginCommandBuffer(cb, &bi));
            VkImageMemoryBarrier b{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER, nullptr, 0, VK_ACCESS_TRANSFER_WRITE_BIT, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, ~0u, ~0u, im[i].image, {1, 0, 1, 0, 2}};
            vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, nullptr, 0, nullptr, 1, &b);
            for (uint32_t e = 0; e < 2; e++) { VkClearColorValue c{{0, e ? 0.2f : 0, e ? 0 : 0.3f, 1}}; VkImageSubresourceRange r{1, 0, 1, e, 1}; vkCmdClearColorImage(cb, im[i].image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, &c, 1, &r); }
            b.oldLayout = b.newLayout; b.newLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL; b.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT; b.dstAccessMask = VK_ACCESS_MEMORY_READ_BIT;
            vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, 0, 0, nullptr, 0, nullptr, 1, &b); VK(vkEndCommandBuffer(cb));
            VkSubmitInfo su{VK_STRUCTURE_TYPE_SUBMIT_INFO, nullptr, 0, nullptr, nullptr, 1, &cb}; VK(vkQueueSubmit(queue, 1, &su, nullptr)); OK(P(xrReleaseSwapchainImage)(sw, nullptr)); rendered++;
            for (uint32_t e = 0; e < 2; e++) pv[e] = {XR_TYPE_COMPOSITION_LAYER_PROJECTION_VIEW, nullptr, v[e].pose, v[e].fov, {sw, {{0, 0}, {(int)w, (int)hh}}, e}};
        }
        XrFrameEndInfo fe{XR_TYPE_FRAME_END_INFO, nullptr, fs.predictedDisplayTime, XR_ENVIRONMENT_BLEND_MODE_OPAQUE, fs.shouldRender ? 1u : 0u, ls}; OK(P(xrEndFrame)(s, &fe));
    }
    vkDeviceWaitIdle(dev); OK(P(xrDestroySwapchain)(sw)); OK(P(xrDestroySession)(s)); OK(P(xrDestroyInstance)(inst));
    printf("%s: %d frames, %d rendered, last state %d, hands seen %d\n", rendered ? "PASS" : "NO IMAGES SHOWN", frames, rendered, state, handsSeen); (void)last;
    return rendered ? 0 : 3;
}
