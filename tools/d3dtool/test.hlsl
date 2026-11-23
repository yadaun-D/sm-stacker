Texture2D tex0 : register(t0);
SamplerState samp0 : register(s0);
cbuffer CB { float4 paint; };

float4 main(float4 pos : SV_POSITION, float2 uv : TEXCOORD0) : SV_TARGET
{
    float4 tc = tex0.Sample(samp0, uv);
    return float4(lerp(paint.rgb, tc.rgb, tc.a), 1.0);
}
