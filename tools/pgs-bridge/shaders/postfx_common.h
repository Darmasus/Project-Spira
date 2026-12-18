// Post-processing (lighting) passes of ps2x_pgs: shared declarations.
#ifndef POSTFX_COMMON_H
#define POSTFX_COMMON_H

layout(std140, set = 0, binding = 10) uniform Params
{
	uvec4 native;     // framebuffer width, height (native pixels), output width, height
	ivec4 circuit;    // where the framebuffer sits in the output: x, y, width, height (single-sampled)
	uvec4 vram;       // framebuffer base block, stride (64 px), PSM, depth base block
	uvec4 vram2;      // depth PSM, DBX, DBY, VRAM byte mask
	vec4 camera;      // tan(vertical fov / 2), display aspect, depth scale, output scale (1 or 2)
	vec4 ao;          // radius, strength, minimum, samples
	vec4 light;       // shaft strength, shaft threshold, bloom strength, bloom threshold
	vec4 tone;        // HDR expansion, highlight shoulder, haze density, haze maximum
	uvec4 debug;      // x: show a layer instead (1 AO, 2 shafts, 3 depth, 4 2D mask, 5 bloom)
} params;

struct Stats
{
	float q80;        // depth percentiles of the 3D pixels
	float q92;
	float light_x;    // light shaft origin (native pixels)
	float light_y;
	vec4 haze;        // average linear colour of the far pixels, w = valid
	vec4 extra;       // x: average linear luminance of the 3D pixels, y: mean light shaft value
};

const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);

float luma(vec3 c)
{
	return dot(c, LUMA);
}

vec3 to_linear(vec3 c)
{
	return pow(max(c, vec3(0.0)), vec3(2.2));
}

vec3 to_display(vec3 c)
{
	return pow(clamp(c, vec3(0.0), vec3(1.0)), vec3(1.0 / 2.2));
}

// HDR expansion: bright LDR pixels (sun patches, sky gaps) become brighter than white.
vec3 expand_hdr(vec3 lin)
{
	float l = clamp(luma(lin) / 0.6, 0.0, 1.0);
	return lin * (1.0 + params.tone.x * l * l * l * 3.0);
}

// Output pixel -> native framebuffer coordinate (pixel units, may be outside).
vec2 output_to_native(vec2 out_pixel_center)
{
	vec2 ss = out_pixel_center / params.camera.w;
	return (ss - vec2(params.circuit.xy)) * vec2(params.native.xy) / vec2(params.circuit.zw);
}

// Native framebuffer pixel centre -> output pixel coordinate.
vec2 native_to_output(vec2 native_pixel_center)
{
	return (native_pixel_center * vec2(params.circuit.zw) / vec2(params.native.xy) + vec2(params.circuit.xy)) *
	       params.camera.w;
}

#endif
