#include <windows.h>
#include <stdio.h>
#include <d3dcompiler.h>

typedef HRESULT(WINAPI *pD3DCompile)(LPCVOID, SIZE_T, LPCSTR, const D3D_SHADER_MACRO*, LPD3DINCLUDE,
    LPCSTR, LPCSTR, UINT, UINT, ID3DBlob**, ID3DBlob**);
typedef HRESULT(WINAPI *pD3DDisassemble)(LPCVOID, SIZE_T, UINT, LPCSTR, ID3DBlob**);

static ID3DBlob* read_file(const char* path) {
    FILE* f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "no input %s\n", path); return NULL; }
    fseek(f, 0, SEEK_END); long n = ftell(f); fseek(f, 0, SEEK_SET);
    ID3DBlob* blob = NULL;
    if (FAILED(D3DCreateBlob(n, &blob))) { fclose(f); return NULL; }
    fread(blob->lpVtbl->GetBufferPointer(blob), 1, n, f);
    fclose(f);
    return blob;
}

static int write_blob(const char* path, ID3DBlob* blob) {
    FILE* f = fopen(path, "wb");
    if (!f) return 0;
    fwrite(blob->lpVtbl->GetBufferPointer(blob), 1, blob->lpVtbl->GetBufferSize(blob), f);
    fclose(f);
    return 1;
}


typedef HRESULT(WINAPI *pD3DDecomp)(LPCVOID, SIZE_T, UINT, UINT, UINT*, UINT, ID3DBlob**, UINT*);

static int do_decompress(const char* inpath, const char* outdir, int skip, int num) {
    FILE* f = fopen(inpath, "rb");
    if (!f) { fprintf(stderr, "no input\n"); return 3; }
    fseek(f, 0, SEEK_END); long n = ftell(f); fseek(f, 0, SEEK_SET);
    n -= skip;
    unsigned char* data = (unsigned char*)malloc(n);
    fseek(f, skip, SEEK_SET);
    fread(data, 1, n, f);
    fclose(f);

    HMODULE lib = LoadLibraryA("d3dcompiler_47.dll");
    pD3DDecomp fn = (pD3DDecomp)GetProcAddress(lib, "D3DDecompressShaders");
    if (!fn) { fprintf(stderr, "no D3DDecompressShaders export\n"); return 4; }

    ID3DBlob** blobs = (ID3DBlob**)calloc(num, sizeof(ID3DBlob*));
    UINT total = 0;
    HRESULT hr = fn(data, n, num, 0, NULL, 0, blobs, &total);
    printf("D3DDecompressShaders(skip=%d num=%d): hr=%08lx total=%u\n", skip, num, (unsigned long)hr, total);
    if (FAILED(hr)) { free(blobs); free(data); return 5; }
    int written = 0;
    for (int i = 0; i < num; i++) {
        if (!blobs[i]) break;
        char path[MAX_PATH];
        snprintf(path, sizeof(path), "%s/shader_%03d.dxbc", outdir, i);
        FILE* o = fopen(path, "wb");
        if (o) {
            fwrite(blobs[i]->lpVtbl->GetBufferPointer(blobs[i]), 1, blobs[i]->lpVtbl->GetBufferSize(blobs[i]), o);
            fclose(o);
            written++;
        }
    }
    printf("written %d blobs to %s\n", written, outdir);
    free(blobs); free(data);
    return 0;
}


typedef struct { const void* ptr; SIZE_T size; } SHADER_DATA_;
typedef HRESULT(WINAPI *pD3DComp)(UINT, SHADER_DATA_*, UINT, ID3DBlob**);

static int do_compress(const char* inpath, const char* outpath) {
    ID3DBlob* src = read_file(inpath);
    if (!src) return 3;
    HMODULE lib = LoadLibraryA("d3dcompiler_47.dll");
    pD3DComp fn = (pD3DComp)GetProcAddress(lib, "D3DCompressShaders");
    if (!fn) { fprintf(stderr, "no D3DCompressShaders\n"); return 4; }
    SHADER_DATA_ sd[8];
    int n = 3;
    sd[0].ptr = src->lpVtbl->GetBufferPointer(src); sd[0].size = src->lpVtbl->GetBufferSize(src);
    {
        ID3DBlob* b2 = read_file("t2.dxbc");
        ID3DBlob* b3 = read_file("t3.dxbc");
        sd[1].ptr = b2->lpVtbl->GetBufferPointer(b2); sd[1].size = b2->lpVtbl->GetBufferSize(b2);
        sd[2].ptr = b3->lpVtbl->GetBufferPointer(b3); sd[2].size = b3->lpVtbl->GetBufferSize(b3);
    }
    ID3DBlob* out = NULL;
    HRESULT hr = fn(n, sd, 0, &out);
    printf("D3DCompressShaders: hr=%08lx\n", (unsigned long)hr);
    if (FAILED(hr)) return 5;
    FILE* f = fopen(outpath, "wb");
    if (f) {
        fwrite(out->lpVtbl->GetBufferPointer(out), 1, out->lpVtbl->GetBufferSize(out), f);
        fclose(f);
        printf("compressed %lu -> %lu bytes: %s\n",
               (unsigned long)sd[0].size, (unsigned long)out->lpVtbl->GetBufferSize(out), outpath);
    }
    return 0;
}

int main(int argc, char** argv) {
    if (argc < 3) {
        printf("usage: %s compile <hlsl_file> <out_dxbc> [entry] [profile]\n", argv[0]);
        printf("       %s disasm <dxbc_file> <out_txt>\n", argv[0]);
        printf("       %s decompress <in_file> <out_dir> [skip] [num]\n", argv[0]);
        return 1;
    }
    HMODULE lib = LoadLibraryA("d3dcompiler_47.dll");
    if (!lib) { fprintf(stderr, "d3dcompiler_47.dll not loaded\n"); return 2; }
    pD3DCompile do_compile = (pD3DCompile)GetProcAddress(lib, "D3DCompile");
    pD3DDisassemble do_disasm = (pD3DDisassemble)GetProcAddress(lib, "D3DDisassemble");

    if (strcmp(argv[1], "compile") == 0) {
        ID3DBlob* src = read_file(argv[2]);
        if (!src) return 3;
        const char* entry = argc > 4 ? argv[4] : "main";
        const char* profile = argc > 5 ? argv[5] : "ps_5_0";
        ID3DBlob *code = NULL, *errs = NULL;
        HRESULT hr = do_compile(src->lpVtbl->GetBufferPointer(src), src->lpVtbl->GetBufferSize(src), NULL, NULL, NULL, entry, profile, 0, 0, &code, &errs);
        if (FAILED(hr)) {
            if (errs) fprintf(stderr, "compile errors:\n%.*s\n", (int)errs->lpVtbl->GetBufferSize(errs), (char*)errs->lpVtbl->GetBufferPointer(errs));
            return 4;
        }
        int ok = write_blob(argv[3], code);
        printf("compiled %lu bytes -> %s\n", (unsigned long)code->lpVtbl->GetBufferSize(code), argv[3]);
        return ok ? 0 : 5;
    }

    if (strcmp(argv[1], "compress") == 0) {
        if (argc < 4) return 1;
        return do_compress(argv[2], argv[3]);
    }

    if (strcmp(argv[1], "decompress") == 0) {
        if (argc < 4) return 1;
        int skip = argc > 4 ? atoi(argv[4]) : 0;
        int num = argc > 5 ? atoi(argv[5]) : 8;
        return do_decompress(argv[2], argv[3], skip, num);
    }

    if (strcmp(argv[1], "disasm") == 0) {
        ID3DBlob* src = read_file(argv[2]);
        if (!src) return 3;
        ID3DBlob* out = NULL;
        HRESULT hr = do_disasm(src->lpVtbl->GetBufferPointer(src), src->lpVtbl->GetBufferSize(src), 0, NULL, &out);
        if (FAILED(hr)) { fprintf(stderr, "disassemble failed hr=%08lx\n", (unsigned long)hr); return 6; }
        int ok = write_blob(argv[3], out);
        printf("disassembled %lu bytes -> %s\n", (unsigned long)out->lpVtbl->GetBufferSize(out), argv[3]);
        return ok ? 0 : 7;
    }
    return 1;
}
