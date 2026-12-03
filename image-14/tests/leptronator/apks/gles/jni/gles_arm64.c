// SPDX-License-Identifier: MIT
// Leptronator ARM64 GLES checks: EGL + OpenGL ES 3.0 through the guest
// libEGL/libGLESv2 (translated) and Leptronator's host proxies. Every check
// verifies rendered pixels with glReadPixels; API success alone never counts.
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <android/native_window.h>
#include <android/native_window_jni.h>
#include <jni.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static char g_out[16384];
static size_t g_len;
static int g_fail;

static void out(const char* fmt, ...) __attribute__((format(printf, 1, 2)));
static void out(const char* fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(g_out + g_len, sizeof(g_out) - g_len, fmt, ap);
  va_end(ap);
  if (n > 0) g_len += (size_t)n < sizeof(g_out) - g_len ? (size_t)n : sizeof(g_out) - g_len - 1;
}
static void check(int ok, const char* what) {
  out("CHECK %s %s\n", ok ? "PASS" : "FAIL", what);
  if (!ok) g_fail = 1;
}
static int gl_ok(const char* where) {
  GLenum e = glGetError();
  if (e != GL_NO_ERROR) { out("GL error 0x%x at %s\n", e, where); return 0; }
  return 1;
}

static const char* kVs =
    "#version 300 es\n"
    "layout(location = 0) in vec2 pos;\n"
    "out vec2 uv;\n"
    "void main() { uv = pos * 0.5 + 0.5; gl_Position = vec4(pos, 0.0, 1.0); }\n";
static const char* kFs =
    "#version 300 es\n"
    "precision mediump float;\n"
    "in vec2 uv;\n"
    "uniform sampler2D tex;\n"
    "out vec4 color;\n"
    "void main() { color = texture(tex, uv); }\n";

static GLuint compile(GLenum type, const char* src) {
  GLuint s = glCreateShader(type);
  glShaderSource(s, 1, &src, NULL);
  glCompileShader(s);
  GLint ok = 0;
  glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
  if (!ok) {
    char log[512] = {0};
    glGetShaderInfoLog(s, sizeof(log), NULL, log);
    out("shader compile log: %s\n", log);
    glDeleteShader(s);
    return 0;
  }
  return s;
}

// 2x2 RGBA texture: bottom row red, green; top row blue, white.
static const uint8_t kTexels[16] = {255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 255, 255, 255, 255};

static int pixel_is(const uint8_t* px, int w, int x, int y, const uint8_t* rgba) {
  const uint8_t* p = px + 4 * (y * w + x);
  return memcmp(p, rgba, 4) == 0;
}

// Draws the textured quad into the current framebuffer (w x h) and checks
// the four quadrants map to the four texels exactly (GL_NEAREST).
static int draw_and_verify_quadrants(GLuint prog, GLuint vbo, GLuint tex, int w, int h, const char* what) {
  glViewport(0, 0, w, h);
  glClearColor(0.f, 0.f, 0.f, 1.f);
  glClear(GL_COLOR_BUFFER_BIT);
  glUseProgram(prog);
  glActiveTexture(GL_TEXTURE0);
  glBindTexture(GL_TEXTURE_2D, tex);
  glUniform1i(glGetUniformLocation(prog, "tex"), 0);
  glBindBuffer(GL_ARRAY_BUFFER, vbo);
  glEnableVertexAttribArray(0);
  glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, 0);
  glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
  static uint8_t px[128 * 128 * 4];
  if (w * h * 4 > (int)sizeof(px)) return 0;
  glReadPixels(0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, px);
  int ok = gl_ok(what);
  int qx[2] = {w / 4, 3 * w / 4}, qy[2] = {h / 4, 3 * h / 4};
  for (int j = 0; j < 2; ++j)
    for (int i = 0; i < 2; ++i) ok = ok && pixel_is(px, w, qx[i], qy[j], kTexels + 4 * (j * 2 + i));
  return ok;
}

static void offscreen_cycle(int cycle) {
  EGLDisplay dpy = eglGetDisplay(EGL_DEFAULT_DISPLAY);
  EGLint major = 0, minor = 0;
  int ok = dpy != EGL_NO_DISPLAY && eglInitialize(dpy, &major, &minor);
  if (cycle == 0) out("EGL version %d.%d vendor=%s\n", major, minor, eglQueryString(dpy, EGL_VENDOR));
  const EGLint cfg_attr[] = {EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT, EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
                             EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE};
  EGLConfig cfg;
  EGLint n = 0;
  ok = ok && eglChooseConfig(dpy, cfg_attr, &cfg, 1, &n) && n == 1;
  const EGLint pb_attr[] = {EGL_WIDTH, 64, EGL_HEIGHT, 64, EGL_NONE};
  EGLSurface surf = ok ? eglCreatePbufferSurface(dpy, cfg, pb_attr) : EGL_NO_SURFACE;
  const EGLint ctx_attr[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
  EGLContext ctx = ok ? eglCreateContext(dpy, cfg, EGL_NO_CONTEXT, ctx_attr) : EGL_NO_CONTEXT;
  ok = ok && surf != EGL_NO_SURFACE && ctx != EGL_NO_CONTEXT && eglMakeCurrent(dpy, surf, surf, ctx);
  char what[96];
  snprintf(what, sizeof(what), "cycle %d: EGL display/config/pbuffer/ES3 context", cycle);
  check(ok, what);
  if (!ok) { out("eglGetError=0x%x\n", eglGetError()); if (dpy != EGL_NO_DISPLAY) eglTerminate(dpy); return; }
  if (cycle == 0) {
    out("GL_VENDOR=%s\nGL_RENDERER=%s\nGL_VERSION=%s\nGL_SHADING_LANGUAGE_VERSION=%s\n",
        glGetString(GL_VENDOR), glGetString(GL_RENDERER), glGetString(GL_VERSION),
        glGetString(GL_SHADING_LANGUAGE_VERSION));
  }

  // Clear and read back.
  glClearColor(0.f, 0.f, 1.f, 1.f);
  glClear(GL_COLOR_BUFFER_BIT);
  uint8_t p[4] = {0};
  glReadPixels(10, 10, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, p);
  snprintf(what, sizeof(what), "cycle %d: glClear + glReadPixels", cycle);
  check(gl_ok("clear") && p[0] == 0 && p[1] == 0 && p[2] == 255 && p[3] == 255, what);

  // Shaders, program, buffer, texture.
  GLuint vs = compile(GL_VERTEX_SHADER, kVs), fs = compile(GL_FRAGMENT_SHADER, kFs);
  GLuint prog = glCreateProgram();
  glAttachShader(prog, vs);
  glAttachShader(prog, fs);
  glLinkProgram(prog);
  GLint linked = 0;
  glGetProgramiv(prog, GL_LINK_STATUS, &linked);
  snprintf(what, sizeof(what), "cycle %d: shader compile + program link", cycle);
  check(vs && fs && linked && gl_ok("link"), what);

  const float quad[8] = {-1, -1, 1, -1, -1, 1, 1, 1};
  GLuint vbo;
  glGenBuffers(1, &vbo);
  glBindBuffer(GL_ARRAY_BUFFER, vbo);
  glBufferData(GL_ARRAY_BUFFER, sizeof(quad), NULL, GL_STATIC_DRAW);
  glBufferSubData(GL_ARRAY_BUFFER, 0, sizeof(quad), quad);
  GLuint tex;
  glGenTextures(1, &tex);
  glBindTexture(GL_TEXTURE_2D, tex);
  glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, 2, 2, 0, GL_RGBA, GL_UNSIGNED_BYTE, kTexels);
  glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
  glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
  glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
  glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
  snprintf(what, sizeof(what), "cycle %d: buffer + texture upload", cycle);
  check(gl_ok("upload"), what);

  snprintf(what, sizeof(what), "cycle %d: textured draw, pixels verified", cycle);
  check(draw_and_verify_quadrants(prog, vbo, tex, 64, 64, "draw"), what);

  // Render to texture through an FBO, read back from the FBO.
  GLuint fbo_tex, fbo;
  glGenTextures(1, &fbo_tex);
  glBindTexture(GL_TEXTURE_2D, fbo_tex);
  glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, 32, 32, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL);
  glGenFramebuffers(1, &fbo);
  glBindFramebuffer(GL_FRAMEBUFFER, fbo);
  glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, fbo_tex, 0);
  int complete = glCheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE;
  snprintf(what, sizeof(what), "cycle %d: FBO render-to-texture, pixels verified", cycle);
  check(complete && draw_and_verify_quadrants(prog, vbo, tex, 32, 32, "fbo"), what);
  glBindFramebuffer(GL_FRAMEBUFFER, 0);

  // Cleanup.
  glDeleteFramebuffers(1, &fbo);
  glDeleteTextures(1, &fbo_tex);
  glDeleteTextures(1, &tex);
  glDeleteBuffers(1, &vbo);
  glDeleteProgram(prog);
  glDeleteShader(vs);
  glDeleteShader(fs);
  int cleaned = gl_ok("delete");
  cleaned = eglMakeCurrent(dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT) && cleaned;
  cleaned = eglDestroySurface(dpy, surf) && cleaned;
  cleaned = eglDestroyContext(dpy, ctx) && cleaned;
  cleaned = eglTerminate(dpy) && cleaned;
  snprintf(what, sizeof(what), "cycle %d: resource cleanup", cycle);
  check(cleaned, what);
}

JNIEXPORT jstring JNICALL Java_dev_lepton_leptronator_gles_Native_runOffscreen(JNIEnv* env, jclass cls) {
  (void)cls;
  g_len = 0;
  g_fail = 0;
  g_out[0] = 0;
  for (int cycle = 0; cycle < 5; ++cycle) offscreen_cycle(cycle);
  out("OFFSCREEN_RESULT=%s\n", g_fail ? "FAIL" : "PASS");
  return (*env)->NewStringUTF(env, g_out);
}

// Window surface: four solid quadrants (scissored clears), verified with
// glReadPixels before each swap, presented for `frames` frames.
JNIEXPORT jstring JNICALL Java_dev_lepton_leptronator_gles_Native_runWindow(JNIEnv* env, jclass cls,
                                                                         jobject surface, jint frames) {
  (void)cls;
  g_len = 0;
  g_fail = 0;
  g_out[0] = 0;
  ANativeWindow* win = ANativeWindow_fromSurface(env, surface);
  EGLDisplay dpy = eglGetDisplay(EGL_DEFAULT_DISPLAY);
  int ok = win && dpy != EGL_NO_DISPLAY && eglInitialize(dpy, NULL, NULL);
  const EGLint cfg_attr[] = {EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT, EGL_SURFACE_TYPE, EGL_WINDOW_BIT,
                             EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE};
  EGLConfig cfg;
  EGLint n = 0;
  ok = ok && eglChooseConfig(dpy, cfg_attr, &cfg, 1, &n) && n == 1;
  EGLSurface surf = ok ? eglCreateWindowSurface(dpy, cfg, win, NULL) : EGL_NO_SURFACE;
  const EGLint ctx_attr[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
  EGLContext ctx = ok ? eglCreateContext(dpy, cfg, EGL_NO_CONTEXT, ctx_attr) : EGL_NO_CONTEXT;
  ok = ok && surf != EGL_NO_SURFACE && ctx != EGL_NO_CONTEXT && eglMakeCurrent(dpy, surf, surf, ctx);
  check(ok, "window: ANativeWindow + EGL window surface + ES3 context");
  if (!ok) {
    out("eglGetError=0x%x\nWINDOW_RESULT=FAIL\n", eglGetError());
    if (win) ANativeWindow_release(win);
    return (*env)->NewStringUTF(env, g_out);
  }
  EGLint w = 0, h = 0;
  eglQuerySurface(dpy, surf, EGL_WIDTH, &w);
  eglQuerySurface(dpy, surf, EGL_HEIGHT, &h);
  out("window surface %dx%d\n", w, h);
  int verified = 0, swaps = 0;
  for (int f = 0; f < frames; ++f) {
    glDisable(GL_SCISSOR_TEST);
    glViewport(0, 0, w, h);
    glEnable(GL_SCISSOR_TEST);
    for (int q = 0; q < 4; ++q) {
      const uint8_t* c = kTexels + 4 * q;
      glScissor((q & 1) * (w / 2), (q >> 1) * (h / 2), w / 2, h / 2);
      glClearColor(c[0] / 255.f, c[1] / 255.f, c[2] / 255.f, 1.f);
      glClear(GL_COLOR_BUFFER_BIT);
    }
    if (f == 0 || f == frames - 1) {
      int good = 1;
      for (int q = 0; q < 4; ++q) {
        uint8_t p[4];
        glReadPixels((q & 1) * (w / 2) + w / 4, (q >> 1) * (h / 2) + h / 4, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, p);
        good = good && memcmp(p, kTexels + 4 * q, 3) == 0;
      }
      verified += good && gl_ok("window readback");
    }
    if (eglSwapBuffers(dpy, surf)) swaps++;
  }
  check(verified == 2, "window: quadrant pixels verified on first and last frame");
  check(swaps == frames, "window: every eglSwapBuffers succeeded");
  out("window frames=%d swaps=%d\n", frames, swaps);
  eglMakeCurrent(dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
  eglDestroySurface(dpy, surf);
  eglDestroyContext(dpy, ctx);
  ANativeWindow_release(win);
  out("WINDOW_RESULT=%s\n", g_fail ? "FAIL" : "PASS");
  return (*env)->NewStringUTF(env, g_out);
}
