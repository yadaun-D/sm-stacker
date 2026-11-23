#include <windows.h>
#include <stdio.h>
#include <stddef.h>

typedef interface ID3DBlob ID3DBlob;
typedef struct ID3DBlob {
    CONST_VTBL struct {
        HRESULT(STDMETHODCALLTYPE *QueryInterface)(ID3DBlob *, REFIID, void **);
        ULONG(STDMETHODCALLTYPE *AddRef)(ID3DBlob *);
        ULONG(STDMETHODCALLTYPE *Release)(ID3DBlob *);
        void *(STDMETHODCALLTYPE *GetBufferPointer)(ID3DBlob *);
        SIZE_T(STDMETHODCALLTYPE *GetBufferSize)(ID3DBlob *);
    } *lpVtbl;
} ID3DBlob;

typedef struct {
    LPCSTR Name;
    LPCSTR Definition;
} SHADER_MACRO_;
typedef struct _D3D_INCLUDE_ D3D_INCLUDE_;

typedef HRESULT(WINAPI *pD3DCompile)(LPCVOID, SIZE_T, LPCSTR, const SHADER_MACRO_ *,
    D3D_INCLUDE_ *, LPCSTR, LPCSTR, UINT, UINT, ID3DBlob **, ID3DBlob **);
typedef HRESULT(WINAPI *pD3DCompile2)(LPCVOID, SIZE_T, LPCSTR, const SHADER_MACRO_ *,
    D3D_INCLUDE_ *, LPCSTR, LPCSTR, UINT, UINT, LPCVOID, SIZE_T, ID3DBlob **, ID3DBlob **);
typedef HRESULT(WINAPI *pD3DCompileFromFile)(LPCWSTR, const SHADER_MACRO_ *, D3D_INCLUDE_ *,
    LPCSTR, LPCSTR, UINT, UINT, ID3DBlob **, ID3DBlob **);

static HMODULE g_real = NULL;
static LONG g_seq = 0;

static HMODULE real_dll(void) {
    if (!g_real) g_real = LoadLibraryA("d3dcmplr_real.dll");
    return g_real;
}

static char *dump_dir(void) {
    static char path[MAX_PATH];
    if (!path[0]) {
        char env[MAX_PATH];
        DWORD n = GetEnvironmentVariableA("SM_SHADER_DUMP", env, sizeof(env));
        if (n > 0 && n < sizeof(env)) strcpy(path, env);
        else strcpy(path, "C:\\smshaderdump");
        CreateDirectoryA(path, NULL);
    }
    return path;
}

static void dump_bytes(const char *prefix, const void *data, SIZE_T size, const char *ext) {
    char path[MAX_PATH];
    int seq = (int)InterlockedIncrement(&g_seq);
    snprintf(path, sizeof(path), "%s\\%04d_%s.%s", dump_dir(), seq, prefix, ext);
    FILE *f = fopen(path, "wb");
    if (f) { fwrite(data, 1, size, f); fclose(f); }
}

static void dump_meta(const char *func, const char *srcName, const char *entry,
                      const char *profile, UINT f1, HRESULT hr) {
    char path[MAX_PATH];
    int seq = (int)g_seq;
    snprintf(path, sizeof(path), "%s\\%04d_meta.txt", dump_dir(), seq);
    FILE *f = fopen(path, "w");
    if (f) {
        fprintf(f, "func=%s\nsrc=%s\nentry=%s\nprofile=%s\nflags=%08x\nhr=%08lx\n",
                func, srcName ? srcName : "(memory)", entry ? entry : "-",
                profile ? profile : "-", f1, (unsigned long)hr);
        fclose(f);
    }
}

HRESULT WINAPI D3DCompile(LPCVOID pSrcData, SIZE_T n, LPCSTR pName,
    const SHADER_MACRO_ *pDef, D3D_INCLUDE_ *pInc, LPCSTR pEntry, LPCSTR pProfile,
    UINT f1, UINT f2, ID3DBlob **ppCode, ID3DBlob **ppErr)
{
    HMODULE h = real_dll();
    if (!h) return E_FAIL;
    pD3DCompile fn = (pD3DCompile)GetProcAddress(h, "D3DCompile");
    if (!fn) return E_FAIL;
    HRESULT hr = fn(pSrcData, n, pName, pDef, pInc, pEntry, pProfile, f1, f2, ppCode, ppErr);
    dump_bytes("src", pSrcData, n, "hlsl");
    if (ppCode && *ppCode)
        dump_bytes("blob", (*ppCode)->lpVtbl->GetBufferPointer(*ppCode),
                   (*ppCode)->lpVtbl->GetBufferSize(*ppCode), "dxbc");
    dump_meta("D3DCompile", pName, pEntry, pProfile, f1, hr);
    return hr;
}

HRESULT WINAPI D3DCompile2(LPCVOID pSrcData, SIZE_T n, LPCSTR pName,
    const SHADER_MACRO_ *pDef, D3D_INCLUDE_ *pInc, LPCSTR pEntry, LPCSTR pProfile,
    UINT f1, UINT f2, LPCVOID pSec, SIZE_T nSec, ID3DBlob **ppCode, ID3DBlob **ppErr)
{
    HMODULE h = real_dll();
    if (!h) return E_FAIL;
    pD3DCompile2 fn = (pD3DCompile2)GetProcAddress(h, "D3DCompile2");
    if (!fn) return E_FAIL;
    HRESULT hr = fn(pSrcData, n, pName, pDef, pInc, pEntry, pProfile, f1, f2, pSec, nSec, ppCode, ppErr);
    dump_bytes("src", pSrcData, n, "hlsl");
    if (ppCode && *ppCode)
        dump_bytes("blob", (*ppCode)->lpVtbl->GetBufferPointer(*ppCode),
                   (*ppCode)->lpVtbl->GetBufferSize(*ppCode), "dxbc");
    dump_meta("D3DCompile2", pName, pEntry, pProfile, f1, hr);
    return hr;
}

HRESULT WINAPI D3DCompileFromFile(LPCWSTR pFile, const SHADER_MACRO_ *pDef,
    D3D_INCLUDE_ *pInc, LPCSTR pEntry, LPCSTR pProfile, UINT f1, UINT f2,
    ID3DBlob **ppCode, ID3DBlob **ppErr)
{
    HMODULE h = real_dll();
    if (!h) return E_FAIL;
    pD3DCompileFromFile fn = (pD3DCompileFromFile)GetProcAddress(h, "D3DCompileFromFile");
    if (!fn) return E_FAIL;
    HRESULT hr = fn(pFile, pDef, pInc, pEntry, pProfile, f1, f2, ppCode, ppErr);
    char name[MAX_PATH];
    WideCharToMultiByte(CP_UTF8, 0, pFile, -1, name, sizeof(name), NULL, NULL);
    dump_bytes("file", name, strlen(name), "txt");
    if (ppCode && *ppCode)
        dump_bytes("blob", (*ppCode)->lpVtbl->GetBufferPointer(*ppCode),
                   (*ppCode)->lpVtbl->GetBufferSize(*ppCode), "dxbc");
    dump_meta("D3DCompileFromFile", name, pEntry, pProfile, f1, hr);
    return hr;
}

BOOL WINAPI DllMain(HINSTANCE hinst, DWORD reason, LPVOID reserved) {
    (void)hinst; (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        dump_dir();
    }
    return TRUE;
}
