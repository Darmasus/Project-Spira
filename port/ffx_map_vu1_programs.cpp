// FFX map VU1 program (code image a0ac0b52) written by hand: one run per map batch (MSCNT),
// from the three places the program stops at (0160 first batch after MSCAL 0020/0030, 01b0 the
// batches after it, 0510 batches with the reflection pass of MSCAL 0040/0050). Same operations
// and VU arithmetic as the generated program (ffx_vu1_programs.cpp, under the bridge's
// round-toward-zero MXCSR), without its block dispatch, cycle and flag pipeline bookkeeping:
// the MAC and clip flags the program reads are taken at the point it reads them. MAC/status
// flags it does not read are left as they were. PS2X_VU1_NATIVE_VERIFY=1 checks it against the
// generated program (ps2_vu1_jit.cpp).
#include "runtime/ps2_vu1_jit_ops.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace
{
using namespace ps2_vu1_jit;
using namespace ps2_vu1_jit::ops;

struct MapVu
{
    Ctx &c;
    VU1State &S;
    uint8_t *M;

    static uint32_t qa(int32_t vi, int32_t offset) { return (static_cast<uint32_t>(vi + offset) << 4) & 0x3FF0u; }
    static int32_t s16(int32_t v) { return static_cast<int32_t>(static_cast<int16_t>(v)); }

    __m128 vf(int r) const { return N4(LOAD4(S.vf[r])); }
    __m128 bc(int r, int lane) const { return _mm_set1_ps(N(S.vf[r][lane])); }
    __m128 accN() const { return N4(LOAD4(S.acc)); }

    void lq(int r, int32_t vi, int32_t offset) { std::memcpy(S.vf[r], M + qa(vi, offset), 16); }
    void sq(int r, int32_t vi, int32_t offset)
    {
        const uint32_t a = qa(vi, offset);
        std::memcpy(M + a, S.vf[r], 16);
        if (c.xgActive)
            xgkickPatch(c, a);
    }
    int32_t ilw(int32_t vi, int32_t offset, int lane) const { return s16(static_cast<int32_t>(ld32(M + qa(vi, offset) + 4u * lane) & 0xFFFFu)); }
    void isw(int32_t value, int32_t vi, int32_t offset, int lane)
    {
        const uint32_t a = qa(vi, offset);
        st32(M + a + 4u * lane, static_cast<uint32_t>(static_cast<uint16_t>(value)));
        if (c.xgActive)
            xgkickPatch(c, a);
    }

    // Upper-pipe operations. DEST is the x8 y4 z2 w1 lane mask.
    template <unsigned DEST> void mul(int d, __m128 a, __m128 b) { STORE4<DEST>(S.vf[d], FLUSH4(_mm_mul_ps(a, b))); }
    template <unsigned DEST> void add(int d, __m128 a, __m128 b) { STORE4<DEST>(S.vf[d], FLUSH4(_mm_add_ps(a, b))); }
    template <unsigned DEST> void sub(int d, __m128 a, __m128 b) { STORE4<DEST>(S.vf[d], FLUSH4(_mm_sub_ps(a, b))); }
    template <unsigned DEST> void mula(__m128 a, __m128 b) { STORE4<DEST>(S.acc, FLUSH4(_mm_mul_ps(a, b))); }
    template <unsigned DEST> void madda(__m128 a, __m128 b) { STORE4<DEST>(S.acc, fmacExact4<kFmacMadd>(a, b, accN()).value); }
    template <unsigned DEST> void madd(int d, __m128 a, __m128 b) { STORE4<DEST>(S.vf[d], fmacExact4<kFmacMadd>(a, b, accN()).value); }
    template <unsigned DEST> void vmax(int d, __m128 a, __m128 b) { STORE4<DEST>(S.vf[d], _mm_max_ps(a, b)); }
    template <unsigned DEST> void vmini(int d, __m128 a, __m128 b) { STORE4<DEST>(S.vf[d], _mm_min_ps(a, b)); }
    void ftoi(int d, int s, double scale) { STORE4<15u>(S.vf[d], F2I4(vf(s), scale)); }
    void move(int d, int s) { std::memcpy(S.vf[d], S.vf[s], 16); }

    // 0748/0750: OPMULA.xyz ACC, a, b | OPMSUB.xyz d, b, a (cross product a x b into d).
    void cross(int d, int a, int b)
    {
        S.acc[0] = FLUSH(N(S.vf[a][1]) * N(S.vf[b][2]));
        S.acc[1] = FLUSH(N(S.vf[a][2]) * N(S.vf[b][0]));
        S.acc[2] = FLUSH(N(S.vf[a][0]) * N(S.vf[b][1]));
        float r[3];
        for (int lane = 0; lane < 3; ++lane)
        {
            static constexpr int kU[3] = {1, 2, 0}, kV[3] = {2, 0, 1};
            const float u = N(S.vf[b][kU[lane]]), v = N(S.vf[a][kV[lane]]), acc = N(S.acc[lane]);
            r[lane] = acc - u * v;
            (void)FIN(r[lane], static_cast<double>(acc) - static_cast<double>(u) * static_cast<double>(v));
        }
        S.vf[d][0] = r[0];
        S.vf[d][1] = r[1];
        S.vf[d][2] = r[2];
    }

    // 05b0: the batch's GIF tag goes to the output; vi10 = vertex count, vi01 = 1 when the tag's
    // y bit 15 says the batch is one strip (no per-strip counts).
    void header()
    {
        mul<15u>(30, vf(30), bc(0, 0));
        S.vi[10] = ilw(S.vi[12], 0, 0);
        mul<15u>(31, vf(31), bc(0, 0));
        S.vi[1] = 0x7FFF;
        S.vi[11] = s16(S.vi[1] + 1);
        S.vi[10] = s16(S.vi[1] & S.vi[10]);
        S.vi[3] = ilw(S.vi[12], 0, 1);
        S.vi[5] = s16(S.vi[3] & S.vi[11]);
        lq(25, S.vi[12], 0);
        sq(25, S.vi[13], 0);
        std::memcpy(lastTag, S.vf[25], sizeof(lastTag));
        const bool oneStrip = static_cast<int16_t>(S.vi[11]) == static_cast<int16_t>(S.vi[5]);
        S.vi[14] = S.vi[13];
        if (!oneStrip)
        {
            S.vi[1] = 0;
            return;
        }
        add<2u>(30, vf(30), bc(0, 3));
        S.vi[9] = S.vi[10];
        add<2u>(31, vf(31), bc(0, 3));
        S.vi[10] = 0;
        S.vi[1] = 1;
    }

    // One vertex of the loop at 0668, as the program runs it (every register it writes).
    void exactVertex()
    {
        c.cyc += 30;
        lq(26, S.vi[12], 2);
        mula<15u>(vf(1), bc(26, 0));
        lq(25, S.vi[12], 1);
        madda<15u>(vf(2), bc(26, 1));
        move(22, 23);
        madda<15u>(vf(3), bc(26, 2));
        move(23, 24);
        madd<15u>(28, vf(4), bc(26, 3));
        S.vi[8] = 0;
        mula<15u>(vf(5), bc(25, 0));
        madda<15u>(vf(6), bc(25, 1));
        madd<15u>(29, vf(7), bc(25, 2));
        opDiv(c, S.vf[0][3], S.vf[28][3]);
        mula<15u>(vf(13), bc(26, 0));
        madda<15u>(vf(14), bc(26, 1));
        madda<15u>(vf(15), bc(26, 2));
        madd<15u>(26, vf(16), bc(26, 3));
        vmax<15u>(29, vf(29), bc(0, 0));
        mul<1u>(28, vf(28), bc(17, 0));
        clip(c, S.vf[26], S.vf[26][3]);
        commitQ(S, c);
        mul<14u>(28, vf(28), _mm_set1_ps(N(S.q)));
        add<1u>(28, vf(28), _mm_set1_ps(N(S.i)));
        S.clip = c.workingClip;
        S.vi[1] = (S.clip & 0x03FFFFu) != 0u ? 1 : 0;
        vmini<1u>(28, vf(28), _mm_set1_ps(N(S.i)));
        const bool twoSided = static_cast<int16_t>(S.vi[6]) != 0;
        vmax<1u>(28, vf(28), bc(17, 1));
        if (!twoSided)
        {
            // 0710: winding factor, then the cross product of the last three
            // positions for the backface test.
            const __m128 winding = _mm_mul_ps(vf(30), vf(31));
            std::memcpy(S.vf[24], S.vf[28], 12);
            STORE4<15u>(S.vf[30], FLUSH4(winding));
            sub<14u>(27, vf(23), vf(22));
            lq(26, S.vi[12], 0);
            sub<14u>(25, vf(28), vf(22));
            S.vi[9] = s16(S.vi[9] - 1);
            mula<14u>(vf(9), bc(29, 0));
            S.vi[12] = s16(S.vi[12] + 3);
            madda<14u>(vf(10), bc(29, 1));
            madda<14u>(vf(11), bc(29, 2));
            sq(26, S.vi[13], 0);
            madd<14u>(26, vf(12), bc(0, 3));
            S.vi[13] = s16(S.vi[13] + 3);
            cross(25, 25, 27);
            ftoi(27, 28, 16.0);
            mul<1u>(26, vf(8), vf(0));
            mul<14u>(26, vf(26), vf(8));
            // 0770: MULz.z vf25, vf25, vf30; its MAC sign bit (z) is what FMAND reads.
            const float za = N(S.vf[25][2]), zb = N(S.vf[30][2]);
            const bool backface = ((fbits(za) ^ fbits(zb)) & 0x80000000u) != 0u;
            {
                const Fmac4 product = fmacExact4<kFmacMul>(vf(25), _mm_set1_ps(zb), vf(25));
                STORE4<2u>(S.vf[25], product.value);
                S.mac = MAC4<2u>(product.flags());
            }
            S.vi[2] = 0x20;
            mul<15u>(30, vf(30), bc(0, 0));
            sq(27, S.vi[13], -1);
            mul<15u>(31, vf(31), bc(0, 0));
            vmax<14u>(26, vf(26), vf(0));
            S.vi[3] = backface ? 0x20 : 0;
            vmini<14u>(26, vf(26), _mm_set1_ps(N(S.i)));
            S.vi[1] = s16(S.vi[1] + S.vi[3]);
            ftoi(29, 26, 1.0);
            if (static_cast<int16_t>(S.vi[1]) != 0)
            {
                S.vi[1] = ilw(S.vi[13], -1, 3);
                S.vi[1] = s16(S.vi[1] | S.vi[11]);
                isw(S.vi[1], S.vi[13], -1, 3);
            }
            sq(29, S.vi[13], -2);
        }
        else
        {
            // 0800: no backface test; ADC only for clipped triangles.
            lq(25, S.vi[12], 0);
            ftoi(27, 28, 16.0);
            if (static_cast<int16_t>(S.vi[1]) != 0)
                S.vi[8] = S.vi[11];
            mula<14u>(vf(9), bc(29, 0));
            S.vi[12] = s16(S.vi[12] + 3);
            madda<14u>(vf(10), bc(29, 1));
            sq(27, S.vi[13], 2);
            madda<14u>(vf(11), bc(29, 2));
            S.vi[1] = ilw(S.vi[13], 2, 3);
            madd<14u>(26, vf(12), bc(0, 3));
            S.vi[1] = s16(S.vi[1] | S.vi[8]);
            mul<1u>(26, vf(8), vf(0));
            isw(S.vi[1], S.vi[13], 2, 3);
            mul<14u>(26, vf(26), vf(8));
            sq(25, S.vi[13], 0);
            vmax<14u>(26, vf(26), vf(0));
            S.vi[9] = s16(S.vi[9] - 1);
            vmini<14u>(26, vf(26), _mm_set1_ps(N(S.i)));
            S.vi[13] = s16(S.vi[13] + 3);
            ftoi(29, 26, 1.0);
            mul<15u>(30, vf(30), bc(0, 0));
            sq(29, S.vi[13], -2);
        }
    }

    // A batch's vertices but its last, four at a time (one per lane: each lane does the same
    // IEEE operations in the same order as exactVertex, so the results are the same bits).
    // Only what later vertices and the output need is kept; the last vertex runs exactVertex,
    // which leaves every register as the program does.
    static constexpr uint32_t kMaxFast = 344; // 1024 qwords of VU memory / 3 per vertex
    struct Fast
    {
        alignas(16) int32_t xyzf[kMaxFast + 4][4];
        alignas(16) int32_t rgba[kMaxFast + 4][4];
        float proj[kMaxFast + 4][4]; // vf28.xyz after the divide
        uint8_t clip[kMaxFast + 4];
        uint32_t divSticky;
    };
    static Fast &fast()
    {
        thread_local Fast f;
        return f;
    }

    static __m128 rowOf(const float *m, __m128 x, __m128 y, __m128 z)
    {
        __m128 r = FLUSH4(_mm_mul_ps(_mm_set1_ps(m[0]), x));
        r = FLUSH4(_mm_add_ps(r, _mm_mul_ps(_mm_set1_ps(m[1]), y)));
        return FLUSH4(_mm_add_ps(r, _mm_mul_ps(_mm_set1_ps(m[2]), z)));
    }
    static __m128 rowOf(const float *m, __m128 x, __m128 y, __m128 z, __m128 w)
    {
        return FLUSH4(_mm_add_ps(rowOf(m, x, y, z), _mm_mul_ps(_mm_set1_ps(m[3]), w)));
    }

    void precompute(uint32_t total)
    {
        Fast &f = fast();
        const int32_t first = S.vi[12];
        // Coefficients by result lane: vf01-04 (position), vf05-07 (colour in), vf13-16 (clip),
        // vf09-12 (colour out), vf08 (colour scale).
        float pos[4][4], colIn[4][3], clipM[4][4], colOut[3][4], scale[3];
        for (int lane = 0; lane < 4; ++lane)
        {
            for (int k = 0; k < 4; ++k)
            {
                pos[lane][k] = N(S.vf[1 + k][lane]);
                clipM[lane][k] = N(S.vf[13 + k][lane]);
            }
            for (int k = 0; k < 3; ++k)
                colIn[lane][k] = N(S.vf[5 + k][lane]);
        }
        for (int lane = 0; lane < 3; ++lane)
        {
            for (int k = 0; k < 4; ++k)
                colOut[lane][k] = N(S.vf[9 + k][lane]);
            scale[lane] = N(S.vf[8][lane]);
        }
        const __m128 zero = _mm_setzero_ps();
        const __m128 one = _mm_set1_ps(N(S.vf[0][3]));
        const __m128 iReg = _mm_set1_ps(N(S.i));
        const __m128 fogScale = _mm_set1_ps(N(S.vf[17][0]));
        const __m128 fogLow = _mm_set1_ps(N(S.vf[17][1]));
        const __m128 signBit = _mm_castsi128_ps(_mm_set1_epi32(static_cast<int>(0x80000000u)));
        const __m128i expMask = _mm_set1_epi32(0x7F800000);
        const __m128i absMask = _mm_set1_epi32(0x7FFFFFFF);
        const int32_t alpha = _mm_cvtsi128_si32(_mm_castps_si128(F2I4(FLUSH4(_mm_mul_ps(_mm_set1_ps(N(S.vf[8][3])), one)), 1.0)));
        uint32_t sticky = 0;
        for (uint32_t k = 0; k < total; k += 4)
        {
            __m128 p[4], q[4];
            for (uint32_t j = 0; j < 4; ++j)
            {
                const int32_t at = first + 3 * static_cast<int32_t>(std::min(k + j, total - 1));
                p[j] = _mm_loadu_ps(reinterpret_cast<const float *>(M + qa(at, 2)));
                q[j] = _mm_loadu_ps(reinterpret_cast<const float *>(M + qa(at, 1)));
            }
            _MM_TRANSPOSE4_PS(p[0], p[1], p[2], p[3]);
            _MM_TRANSPOSE4_PS(q[0], q[1], q[2], q[3]);
            const __m128 px = N4(p[0]), py = N4(p[1]), pz = N4(p[2]), pw = N4(p[3]);
            const __m128 cx = N4(q[0]), cy = N4(q[1]), cz = N4(q[2]);

            // 0670-0688 (vf28), 0690-06a0 (vf29), 06a8-06c0 (vf26, clip), 06c8 MAX.
            const __m128 hx = rowOf(pos[0], px, py, pz, pw), hy = rowOf(pos[1], px, py, pz, pw);
            const __m128 hz = rowOf(pos[2], px, py, pz, pw), hw = rowOf(pos[3], px, py, pz, pw);
            const __m128 lr = _mm_max_ps(rowOf(colIn[0], cx, cy, cz), zero);
            const __m128 lg = _mm_max_ps(rowOf(colIn[1], cx, cy, cz), zero);
            const __m128 lb = _mm_max_ps(rowOf(colIn[2], cx, cy, cz), zero);
            const __m128i kx = _mm_castps_si128(rowOf(clipM[0], px, py, pz, pw));
            const __m128i ky = _mm_castps_si128(rowOf(clipM[1], px, py, pz, pw));
            const __m128i kz = _mm_castps_si128(rowOf(clipM[2], px, py, pz, pw));
            const __m128i kw = _mm_castps_si128(rowOf(clipM[3], px, py, pz, pw));

            // DIV Q, vf00w, vf28w (opDiv): 1/w, the signed largest float for w = 0.
            const __m128 wZero = _mm_cmpeq_ps(hw, zero);
            sticky |= _mm_movemask_ps(wZero) != 0 ? 0x20u : 0u;
            const __m128 qv = _mm_blendv_ps(N4(_mm_div_ps(one, hw)),
                                            _mm_or_ps(_mm_and_ps(hw, signBit), _mm_castsi128_ps(_mm_set1_epi32(0x7F7FFFFF))), wZero);

            // 06d0-0708: fog from w, the position divided by w.
            __m128 fog = FLUSH4(_mm_mul_ps(hw, fogScale));
            const __m128 sx = FLUSH4(_mm_mul_ps(hx, qv)), sy = FLUSH4(_mm_mul_ps(hy, qv)), sz = FLUSH4(_mm_mul_ps(hz, qv));
            fog = FLUSH4(_mm_add_ps(fog, iReg));
            fog = _mm_min_ps(fog, iReg);
            fog = _mm_max_ps(fog, fogLow);

            // CLIPw.xyz against |w| (clip()).
            const __m128i limit = _mm_blendv_epi8(_mm_and_si128(kw, absMask), _mm_set1_epi32(0x007FFFFF),
                                                  _mm_cmpeq_epi32(_mm_and_si128(kw, expMask), _mm_setzero_si128()));
            const __m128i flip = _mm_set1_epi32(static_cast<int>(0x80000000u));
            __m128i flags = _mm_setzero_si128();
            const __m128i axes[3] = {kx, ky, kz};
            for (int axis = 0; axis < 3; ++axis)
            {
                flags = _mm_or_si128(flags, _mm_and_si128(_mm_cmpgt_epi32(axes[axis], limit), _mm_set1_epi32(1 << (2 * axis))));
                flags = _mm_or_si128(flags, _mm_and_si128(_mm_cmpgt_epi32(_mm_xor_si128(axes[axis], flip), limit),
                                                          _mm_set1_epi32(2 << (2 * axis))));
            }

            // 0728-0798: colour out, scaled by vf08, clamped to 0..255; FTOI0 / FTOI4.
            __m128 rgb[3];
            const __m128 lit[3] = {lr, lg, lb};
            for (int lane = 0; lane < 3; ++lane)
            {
                __m128 v = rowOf(colOut[lane], lit[0], lit[1], lit[2], one);
                v = FLUSH4(_mm_mul_ps(v, _mm_set1_ps(scale[lane])));
                v = _mm_max_ps(v, zero);
                rgb[lane] = _mm_min_ps(v, iReg);
            }
            __m128 xyzf[4] = {F2I4(sx, 16.0), F2I4(sy, 16.0), F2I4(sz, 16.0), F2I4(fog, 16.0)};
            __m128 col[4] = {F2I4(rgb[0], 1.0), F2I4(rgb[1], 1.0), F2I4(rgb[2], 1.0), _mm_castsi128_ps(_mm_set1_epi32(alpha))};
            __m128 proj[4] = {sx, sy, sz, zero};
            _MM_TRANSPOSE4_PS(xyzf[0], xyzf[1], xyzf[2], xyzf[3]);
            _MM_TRANSPOSE4_PS(col[0], col[1], col[2], col[3]);
            _MM_TRANSPOSE4_PS(proj[0], proj[1], proj[2], proj[3]);
            alignas(16) int32_t clipFlags[4];
            _mm_store_si128(reinterpret_cast<__m128i *>(clipFlags), flags);
            for (uint32_t j = 0; j < 4 && k + j < total; ++j)
            {
                _mm_store_ps(reinterpret_cast<float *>(f.xyzf[k + j]), xyzf[j]);
                _mm_store_ps(reinterpret_cast<float *>(f.rgba[k + j]), col[j]);
                _mm_storeu_ps(f.proj[k + j], proj[j]);
                f.clip[k + j] = static_cast<uint8_t>(clipFlags[j]);
            }
        }
        f.divSticky = sticky;
    }

    // exactVertex for a precomputed vertex: the registers later vertices read (vf22-24, vf30,
    // vf31, the clip flags, the loop counters) and the output, nothing else.
    void fastVertex(uint32_t k, bool twoSided)
    {
        const Fast &f = fast();
        c.cyc += 30;
        move(22, 23);
        move(23, 24);
        c.workingClip = ((c.workingClip << 6) | f.clip[k]) & 0xFFFFFFu;
        bool adc = (c.workingClip & 0x03FFFFu) != 0u;
        if (!twoSided)
        {
            STORE4<15u>(S.vf[30], FLUSH4(_mm_mul_ps(vf(30), vf(31))));
            S.vf[24][0] = f.proj[k][0];
            S.vf[24][1] = f.proj[k][1];
            S.vf[24][2] = f.proj[k][2];
            // z of (position - vf22) x (vf23 - vf22) (0718-0750), its sign against the winding.
            const float ex = FLUSH(N(S.vf[23][0]) - N(S.vf[22][0])), ey = FLUSH(N(S.vf[23][1]) - N(S.vf[22][1]));
            const float dx = FLUSH(N(f.proj[k][0]) - N(S.vf[22][0])), dy = FLUSH(N(f.proj[k][1]) - N(S.vf[22][1]));
            const float acc = FLUSH(dx * ey);
            float z = acc - ex * dy;
            (void)FIN(z, static_cast<double>(acc) - static_cast<double>(ex) * static_cast<double>(dy));
            adc = adc || ((fbits(N(z)) ^ fbits(N(S.vf[30][2]))) & 0x80000000u) != 0u;
            mul<15u>(30, vf(30), bc(0, 0));
            mul<15u>(31, vf(31), bc(0, 0));
        }
        else
        {
            mul<15u>(30, vf(30), bc(0, 0));
        }
        // [uv, rgba, xyz]: the input's first qword as it is; ADC in the position's w (two-sided:
        // its w always goes through ILW/IOR/ISW, keeping the low 16 bits).
        std::memcpy(M + qa(S.vi[13], 0), M + qa(S.vi[12], 0), 16);
        std::memcpy(M + qa(S.vi[13], 1), f.rgba[k], 16);
        uint32_t xyz[4];
        std::memcpy(xyz, f.xyzf[k], 16);
        if (adc || twoSided)
            xyz[3] = (xyz[3] & 0xFFFFu) | (adc ? 0x8000u : 0u);
        std::memcpy(M + qa(S.vi[13], 2), xyz, 16);
        S.vi[9] = s16(S.vi[9] - 1);
        S.vi[12] = s16(S.vi[12] + 3);
        S.vi[13] = s16(S.vi[13] + 3);
    }

    // 0630: transform, light, fog and cull every vertex; XGKICK vi14.
    bool vertices()
    {
        S.vi[12] = s16(S.vi[12] + 1);
        S.vi[13] = s16(S.vi[13] + 1);
        bool stripStart = S.vi[1] == 0;
        const bool twoSided = static_cast<int16_t>(S.vi[6]) != 0;
        // The batch's vertex count: one strip (vi09) or the strips' total (vi10).
        const uint32_t total = stripStart ? static_cast<uint16_t>(S.vi[10]) : static_cast<uint16_t>(S.vi[9]);
        static const bool exactOnly = std::getenv("PS2X_VU1_NATIVE_EXACT") != nullptr;
        const bool useFast = !exactOnly && !c.xgActive && total >= 2u && total <= kMaxFast;
        if (useFast)
            precompute(total);
        const int32_t firstInput = S.vi[12];
        std::memcpy(mainTag, lastTag, sizeof(mainTag));
        // The GS makes the triangles from the tag's PRIM: a strip one at every vertex from the
        // third on, a list (character parts) one at every third vertex counted from the tag. The
        // other windows of a list join corners of neighbouring triangles: never cut those.
        const uint32_t primType = ((mainTag[1] >> 14) & 1u) ? ((mainTag[1] >> 15) & 7u) : 0u;
        std::vector<uint32_t> &dropped = droppedTriangles();
        dropped.clear();
        uint32_t k = 0, inStrip = 0;
        for (;;)
        {
            if (stripStart)
            {
                // 0650: next strip's length, FCSET 0xfff (its first two vertices draw nothing).
                S.vi[9] = ilw(S.vi[12], 0, 3);
                add<2u>(30, vf(30), bc(0, 3));
                c.workingClip = 0x000FFFu;
                sub<2u>(31, vf(31), bc(0, 3));
                S.vi[10] = s16(S.vi[10] - S.vi[9]);
                inStrip = 0;
            }
            stripStart = true;
            do
            {
                if (useFast && k + 1u < total)
                    fastVertex(k, twoSided);
                else
                {
                    if (useFast && k + 1u == total)
                        S.status |= fast().divSticky << 6;
                    exactVertex();
                }
                // A triangle of this strip (its third vertex on) dropped by the clip test.
                // PS2X_MAP_CLIP_DEBUG=3 (tests): every triangle goes through the clipping as well.
                static const bool clipAll = std::getenv("PS2X_MAP_CLIP_DEBUG") && std::atoi(std::getenv("PS2X_MAP_CLIP_DEBUG")) >= 3;
                const bool triangle = primType == 4u || (primType == 3u && k % 3u == 2u);
                if (inStrip >= 2u && triangle && (clipAll || (c.workingClip & 0x03FFFFu) != 0u))
                    dropped.push_back(k | ((c.workingClip & 0x03FFFFu) << 12));
                ++inStrip;
                ++k;
            } while (static_cast<int16_t>(S.vi[9]) != 0);
            if (static_cast<int16_t>(S.vi[10]) == 0)
                break;
            if (twoSided)
                mul<15u>(31, vf(31), bc(0, 0)); // 0888 (delay slot of the strip branch)
        }
        if (twoSided)
            mul<15u>(31, vf(31), bc(0, 0)); // 0888 on the way out
        if (!kick())
            return false;
        if (!dropped.empty())
            clipDropped(firstInput, twoSided, dropped);
        return true;
    }

    // ---- Clipping (not part of the PS2 program; PS2X_MAP_CLIP=0 leaves it out) ----
    //
    // The program drops a triangle whole when one of its vertices is outside the clip volume
    // (|x|, |y|, |z| <= w of vf13-16 x position). Ground reaching past the camera or the guard
    // band goes missing that way, and the widescreen view shows more of it. The dropped
    // triangles are cut to the volume and sent after the batch as one more strip of separate
    // triangles (ADC on two of every three vertices) under the batch's own GIF tag.
    uint32_t lastTag[4] = {}; // header(): the batch's GIF tag
    uint32_t mainTag[4] = {}; // the main pass's
    static std::vector<uint32_t> &droppedTriangles()
    {
        thread_local std::vector<uint32_t> list; // vertex index | clip flags << 12
        return list;
    }

    struct ClipVertex
    {
        float p[4];   // position (input)
        float col[3]; // colour (input)
        float uv[2];
        float k[4];   // clip-space (vf13-16)
    };

    static ClipVertex lerp(const ClipVertex &a, const ClipVertex &b, float t)
    {
        ClipVertex r;
        for (int i = 0; i < 4; ++i)
        {
            r.p[i] = a.p[i] + (b.p[i] - a.p[i]) * t;
            r.k[i] = a.k[i] + (b.k[i] - a.k[i]) * t;
        }
        for (int i = 0; i < 3; ++i)
            r.col[i] = a.col[i] + (b.col[i] - a.col[i]) * t;
        for (int i = 0; i < 2; ++i)
            r.uv[i] = a.uv[i] + (b.uv[i] - a.uv[i]) * t;
        return r;
    }

    struct ClipStats
    {
        uint64_t dropped = 0, kept = 0, backfaces = 0, empty = 0, triangles = 0, onScreen = 0;
        uint64_t byPlane[6] = {};
    };
    static ClipStats &clipStats()
    {
        static ClipStats s;
        return s;
    }

    void clipDropped(int32_t firstInput, bool twoSided, const std::vector<uint32_t> &dropped)
    {
        static const int planes = []
        {
            // PS2X_MAP_CLIP=0: off; otherwise a mask of the planes cut against (bit 0 +x, 1 -x,
            // 2 +y, 3 -y, 4 +z, 5 -z; default all).
            const char *e = std::getenv("PS2X_MAP_CLIP");
            return e ? static_cast<int>(std::strtol(e, nullptr, 0)) : 0x3F;
        }();
        // PS2X_MAP_CLIP_DEBUG=1: statistics every 5 s; =2 also paints the triangles made magenta.
        static const int debugLevel = std::getenv("PS2X_MAP_CLIP_DEBUG") ? std::atoi(std::getenv("PS2X_MAP_CLIP_DEBUG")) : 0;
        static const bool debug = debugLevel > 0;
        if (planes == 0)
            return;
        // The tag must be PACKED UV, RGBAQ, XYZF2, as the program's vertices are.
        const uint32_t nreg = mainTag[1] >> 28, flg = (mainTag[1] >> 26) & 3u;
        if (debug)
        {
            static int traced = 0;
            if (traced < 5)
            {
                ++traced;
                std::fprintf(stderr, "[mapclip] call: %zu dropped, tag %08x %08x %08x %08x\n", dropped.size(), mainTag[0],
                             mainTag[1], mainTag[2], mainTag[3]);
            }
        }
        if (nreg != 3u || flg != 0u || (mainTag[2] & 0xFFFu) != 0x413u)
            return;

        float pm[4][4], cm[4][4], li[3][3], lo[4][3], scale[3];
        for (int c4 = 0; c4 < 4; ++c4)
            for (int lane = 0; lane < 4; ++lane)
            {
                pm[c4][lane] = N(S.vf[1 + c4][lane]);
                cm[c4][lane] = N(S.vf[13 + c4][lane]);
            }
        for (int lane = 0; lane < 3; ++lane)
        {
            for (int c3 = 0; c3 < 3; ++c3)
                li[c3][lane] = N(S.vf[5 + c3][lane]);
            for (int c4 = 0; c4 < 4; ++c4)
                lo[c4][lane] = N(S.vf[9 + c4][lane]);
            scale[lane] = N(S.vf[8][lane]);
        }
        const float iReg = N(S.i), fogScale = N(S.vf[17][0]), fogLow = N(S.vf[17][1]);
        const int32_t alpha = static_cast<int32_t>(std::max(-2147483648.0, std::min(2147483647.0, static_cast<double>(N(S.vf[8][3])))));
        auto toInt = [](float v, double scaleBy)
        {
            return static_cast<int32_t>(std::max(-2147483648.0, std::min(2147483647.0, static_cast<double>(v) * scaleBy)));
        };
        auto load = [&](uint32_t vertex)
        {
            ClipVertex v;
            const int32_t at = firstInput + 3 * static_cast<int32_t>(vertex);
            int32_t uv[2];
            std::memcpy(uv, M + qa(at, 0), 8);
            v.uv[0] = static_cast<float>(uv[0]);
            v.uv[1] = static_cast<float>(uv[1]);
            for (int i = 0; i < 3; ++i)
                v.col[i] = N(ld32f(M + qa(at, 1) + 4u * i));
            for (int i = 0; i < 4; ++i)
                v.p[i] = N(ld32f(M + qa(at, 2) + 4u * i));
            for (int lane = 0; lane < 4; ++lane)
                v.k[lane] = cm[0][lane] * v.p[0] + cm[1][lane] * v.p[1] + cm[2][lane] * v.p[2] + cm[3][lane] * v.p[3];
            return v;
        };

        thread_local std::vector<uint8_t> packet;
        packet.assign(16, 0);
        uint32_t loops = 0;
        ClipStats &st = clipStats();
        for (const uint32_t entry : dropped)
        {
            const uint32_t vertex = entry & 0xFFFu;
            const uint32_t flags = entry >> 12;
            ++st.dropped;
            const uint32_t any = (flags | (flags >> 6) | (flags >> 12)) & 0x3Fu;
            for (int b = 0; b < 6; ++b)
                st.byPlane[b] += (any >> b) & 1u;
            if ((any & ~static_cast<uint32_t>(planes)) != 0u)
                continue; // outside a plane not cut against: dropped as the program does
            // All three corners past the same plane (CLIP's |w| test implies w -+ x < 0): nothing
            // is left of it, without cutting.
            if ((flags & (flags >> 6) & (flags >> 12) & static_cast<uint32_t>(planes) & 0x3Fu) != 0u)
            {
                ++st.empty;
                continue;
            }
            ClipVertex poly[12], next[12];
            int n = 3;
            for (int i = 0; i < 3; ++i)
                poly[i] = load(vertex - 2u + static_cast<uint32_t>(i));
            for (int plane = 0; plane < 6 && n >= 3; ++plane)
            {
                if (!(planes & (1 << plane)))
                    continue;
                const int axis = plane / 2;
                const float sign = (plane & 1) ? 1.0f : -1.0f; // +x: w - x >= 0; -x: w + x >= 0
                int m = 0;
                for (int i = 0; i < n; ++i)
                {
                    const ClipVertex &a = poly[i], &b = poly[(i + 1) % n];
                    const float da = a.k[3] + sign * a.k[axis], db = b.k[3] + sign * b.k[axis];
                    if (da >= 0.0f && m < 12)
                        next[m++] = a;
                    if ((da >= 0.0f) != (db >= 0.0f) && m < 12)
                        next[m++] = lerp(a, b, da / (da - db));
                }
                n = m;
                for (int i = 0; i < n; ++i)
                    poly[i] = next[i];
            }
            if (n < 3)
            {
                ++st.empty;
                continue;
            }
            // The program's transform of each corner (vf28, fog, vf29 -> colour).
            int32_t rec[12][3][4];
            float sx[12], sy[12];
            bool ok = true;
            for (int i = 0; i < n && ok; ++i)
            {
                const ClipVertex &v = poly[i];
                float h[4];
                for (int lane = 0; lane < 4; ++lane)
                    h[lane] = pm[0][lane] * v.p[0] + pm[1][lane] * v.p[1] + pm[2][lane] * v.p[2] + pm[3][lane] * v.p[3];
                if (!(h[3] > 1e-6f))
                {
                    ok = false;
                    break;
                }
                const float q = 1.0f / h[3];
                sx[i] = h[0] * q;
                sy[i] = h[1] * q;
                const float fog = std::max(std::min(h[3] * fogScale + iReg, iReg), fogLow);
                float lit[3];
                for (int lane = 0; lane < 3; ++lane)
                    lit[lane] = std::max(li[0][lane] * v.col[0] + li[1][lane] * v.col[1] + li[2][lane] * v.col[2], 0.0f);
                for (int lane = 0; lane < 3; ++lane)
                {
                    const float colour = (lo[0][lane] * lit[0] + lo[1][lane] * lit[1] + lo[2][lane] * lit[2] + lo[3][lane]) * scale[lane];
                    rec[i][1][lane] = toInt(std::max(std::min(colour, iReg), 0.0f), 1.0);
                }
                rec[i][1][3] = alpha;
                if (debugLevel >= 2)
                {
                    rec[i][1][0] = 255;
                    rec[i][1][1] = 0;
                    rec[i][1][2] = 255;
                }
                rec[i][0][0] = static_cast<int32_t>(std::lround(v.uv[0]));
                rec[i][0][1] = static_cast<int32_t>(std::lround(v.uv[1]));
                rec[i][0][2] = 0;
                rec[i][0][3] = 0;
                rec[i][2][0] = toInt(sx[i], 16.0);
                rec[i][2][1] = toInt(sy[i], 16.0);
                rec[i][2][2] = toInt(h[2] * q, 16.0);
                rec[i][2][3] = toInt(fog, 16.0) & 0xFFFF;
            }
            if (!ok)
            {
                ++st.empty;
                continue;
            }
            if (!twoSided)
            {
                // The program's backface rule (cross z of the first, second and third corner,
                // sign bit set: dropped) on the cut polygon: kept when its signed area is < 0.
                double area = 0.0;
                for (int i = 0; i < n; ++i)
                    area += static_cast<double>(sx[i]) * sy[(i + 1) % n] - static_cast<double>(sx[(i + 1) % n]) * sy[i];
                if (!(area < 0.0))
                {
                    ++st.backfaces;
                    continue;
                }
            }
            ++st.kept;
            {
                // On the 640x448 picture around the GS centre (2048, 2048)?
                float x0 = sx[0], x1 = sx[0], y0 = sy[0], y1 = sy[0];
                for (int i = 1; i < n; ++i)
                {
                    x0 = std::min(x0, sx[i]);
                    x1 = std::max(x1, sx[i]);
                    y0 = std::min(y0, sy[i]);
                    y1 = std::max(y1, sy[i]);
                }
                st.onScreen += x1 >= 2048.0f - 320.0f && x0 <= 2048.0f + 320.0f && y1 >= 2048.0f - 224.0f && y0 <= 2048.0f + 224.0f;
            }
            for (int t = 1; t + 1 < n && loops + 3u <= 0x7FFFu; ++t)
            {
                const int corner[3] = {0, t, t + 1};
                for (int j = 0; j < 3; ++j)
                {
                    int32_t r[3][4];
                    std::memcpy(r, rec[corner[j]], sizeof(r));
                    if (j < 2)
                        r[2][3] |= 0x8000; // ADC: no triangle ends here
                    const size_t at = packet.size();
                    packet.resize(at + sizeof(r));
                    std::memcpy(packet.data() + at, r, sizeof(r));
                }
                loops += 3u;
                ++st.triangles;
            }
        }
        if (debug)
        {
            static auto last = std::chrono::steady_clock::now();
            const auto now = std::chrono::steady_clock::now();
            if (std::chrono::duration<double>(now - last).count() >= 5.0)
            {
                last = now;
                std::fprintf(stderr, "[mapclip] dropped %llu: kept %llu (%llu triangles, %llu on screen), backfaces %llu, empty %llu | planes +x %llu -x %llu +y %llu -y %llu +z %llu -z %llu\n",
                             (unsigned long long)st.dropped, (unsigned long long)st.kept, (unsigned long long)st.triangles, (unsigned long long)st.onScreen,
                             (unsigned long long)st.backfaces, (unsigned long long)st.empty,
                             (unsigned long long)st.byPlane[0], (unsigned long long)st.byPlane[1], (unsigned long long)st.byPlane[2],
                             (unsigned long long)st.byPlane[3], (unsigned long long)st.byPlane[4], (unsigned long long)st.byPlane[5]);
                std::fprintf(stderr, "[mapclip] proj vf01-04 cols:");
                for (int c4 = 0; c4 < 4; ++c4)
                    std::fprintf(stderr, " (%g %g %g %g)", pm[c4][0], pm[c4][1], pm[c4][2], pm[c4][3]);
                std::fprintf(stderr, "\n[mapclip] clip vf13-16 cols:");
                for (int c4 = 0; c4 < 4; ++c4)
                    std::fprintf(stderr, " (%g %g %g %g)", cm[c4][0], cm[c4][1], cm[c4][2], cm[c4][3]);
                std::fprintf(stderr, "\n");
                st = ClipStats{};
            }
        }
        if (!loops)
            return;
        uint32_t tag[4];
        std::memcpy(tag, mainTag, sizeof(tag));
        tag[0] = (tag[0] & ~0xFFFFu) | loops | 0x8000u; // NLOOP, EOP
        std::memcpy(packet.data(), tag, sizeof(tag));
        submitExtraPacket(c, packet.data(), static_cast<uint32_t>(packet.size()));
    }

    bool kick()
    {
        if (c.xgActive && c.cyc < c.xgEnd)
            c.cyc = c.xgEnd; // XGKICK waits for the previous transfer
        c.cyc += 2;
        if (!xgkickReady(c, 0, S.vi[14]))
            return false;
        xgkickStart(c);
        return true;
    }

    // 0aa8: the reflection pass: texture coordinates from the eye vector reflected about the
    // normal (vf27), the batch's positions again and the colour from row 29; XGKICK vi14.
    bool reflection()
    {
        S.vi[12] = s16(S.vi[12] + 1);
        S.vi[13] = s16(S.vi[13] + 1);
        lq(18, 0, 30);
        lq(19, 0, 31);
        lq(20, 0, 32);
        lq(21, 0, 33);
        lq(16, 0, 34);
        S.vi[2] = ilw(S.vi[12], -1, 0);
        lq(8, 0, 29);
        lq(26, 0, 37);
        if (static_cast<int16_t>(S.vi[1]) == 0)
            lq(26, 0, 36);
        sq(26, S.vi[13], -1);
        isw(S.vi[2], S.vi[13], -1, 0);
        bool stripStart = static_cast<int16_t>(S.vi[1]) == 0;
        lq(26, S.vi[12], 2); // 0b28 (delay slot)
        for (;;)
        {
            if (stripStart)
            {
                S.vi[9] = ilw(S.vi[12], 0, 3);
                S.vi[10] = s16(S.vi[10] - S.vi[9]);
                lq(26, S.vi[12], 2);
            }
            stripStart = true;
            do
            {
                c.cyc += 40;
                sub<14u>(24, vf(26), vf(21));
                lq(27, S.vi[12], 1);
                mula<15u>(vf(1), bc(26, 0));
                madda<15u>(vf(2), bc(26, 1));
                S.vi[1] = ilw(S.vi[5], 2, 3);
                madda<15u>(vf(3), bc(26, 2));
                S.vi[9] = s16(S.vi[9] - 1);
                madd<15u>(28, vf(4), bc(26, 3));
                c.pPend[0] = NR(efuRleng(S.vf[24]));
                sq(8, S.vi[13], 1);
                S.vi[5] = s16(S.vi[5] + 3);
                mul<14u>(14, vf(27), vf(16));
                opDiv(c, S.vf[0][3], S.vf[28][3]);
                add<8u>(14, vf(14), bc(14, 1));
                commitQ(S, c);
                mul<15u>(28, vf(28), _mm_set1_ps(N(S.q)));
                add<8u>(14, vf(14), bc(14, 2));
                ftoi(28, 28, 16.0);
                mul<8u>(14, vf(14), bc(16, 3));
                mul<2u>(25, vf(0), bc(0, 2));
                sq(28, S.vi[13], 2);
                mul<14u>(26, vf(27), bc(14, 0));
                add<2u>(25, vf(25), bc(0, 3));
                isw(S.vi[1], S.vi[13], 2, 3);
                S.p = c.pPend[0];
                S.vf[15][0] = S.p;
                mul<14u>(13, vf(24), bc(15, 0));
                sub<14u>(13, vf(13), vf(26));
                S.i = N(bitsf(0x3F000000u));
                mula<12u>(vf(18), bc(13, 0));
                S.vi[13] = s16(S.vi[13] + 3);
                madda<12u>(vf(19), bc(13, 1));
                S.vi[12] = s16(S.vi[12] + 3);
                madd<12u>(14, vf(20), bc(13, 2));
                mul<12u>(25, vf(14), bc(21, 3));
                add<12u>(25, vf(25), _mm_set1_ps(N(S.i)));
                lq(26, S.vi[12], 2);
                {
                    const Fmac4 scaled = fmacExact4<kFmacMul>(vf(25), _mm_set1_ps(N(S.q)), vf(25));
                    STORE4<14u>(S.vf[25], scaled.value);
                    S.mac = MAC4<14u>(scaled.flags());
                }
                sq(25, S.vi[13], -3);
            } while (static_cast<int16_t>(S.vi[9]) != 0);
            if (static_cast<int16_t>(S.vi[10]) == 0)
                break;
        }
        if (!kick())
            return false;
        S.i = 255.0f;
        lq(8, 0, 35);
        lq(13, 0, 12);
        lq(14, 0, 13);
        lq(15, 0, 14);
        lq(16, 0, 15);
        lq(18, 0, 8);
        lq(19, 0, 9);
        lq(20, 0, 10);
        lq(21, 0, 11);
        return true;
    }

    // XTOP, the input (TOP + 2) and output (TOP + 0xb9) pointers, 05b0.
    void begin(int32_t returnPc)
    {
        S.vi[1] = s16(static_cast<int32_t>(S.top & 0x3FFu));
        S.vi[12] = s16(S.vi[1] + 2);
        S.vi[13] = s16(S.vi[1] + 0xB9);
        S.vi[15] = returnPc / 8;
        header();
    }
};

// A run that the hand-written program cannot finish (a GIF tag XGKICK refuses) has already
// changed VU1 state, so it is not handed back to the generated program: report it.
int refused(Ctx &c, uint32_t pc)
{
    static int reported = 0;
    if (reported++ < 10)
        std::fprintf(stderr, "[vu1native] map program: XGKICK refused at %04x\n", pc);
    return endProgram(c, pc);
}

int entry0160(Ctx &c)
{
    MapVu m{c, *c.s, c.mem};
    m.begin(0x0188);
    m.S.vi[14] = MapVu::s16(m.S.vi[13] - 2);
    m.S.vi[15] = 0x01A0 / 8;
    if (!m.vertices())
        return refused(c, 0x01b0u);
    m.S.i = 255.0f;
    return endProgram(c, 0x01b0u);
}

int entry01b0(Ctx &c)
{
    MapVu m{c, *c.s, c.mem};
    m.begin(0x01D8);
    m.S.vi[15] = 0x01E8 / 8;
    if (!m.vertices())
        return refused(c, 0x01b0u);
    m.S.i = 255.0f;
    return endProgram(c, 0x01b0u);
}

int entry0510(Ctx &c)
{
    MapVu m{c, *c.s, c.mem};
    m.begin(0x0538);
    m.S.vi[14] = MapVu::s16(m.S.vi[13] - 2);
    m.S.vi[15] = 0x0550 / 8;
    if (!m.vertices())
        return refused(c, 0x0510u);
    // 0550: the reflection pass writes over the batch's input.
    m.S.vi[1] = MapVu::s16(static_cast<int32_t>(m.S.top & 0x3FFu));
    m.S.vi[12] = MapVu::s16(m.S.vi[1] + 2);
    m.S.vi[13] = MapVu::s16(m.S.vi[1] + 2);
    m.S.vi[15] = 0x0578 / 8;
    m.header();
    m.S.vi[5] = MapVu::s16(static_cast<int32_t>(m.S.top & 0x3FFu));
    m.S.vi[5] = MapVu::s16(m.S.vi[5] + 0xBA);
    m.S.vi[14] = MapVu::s16(m.S.vi[13] - 2);
    m.S.vi[15] = 0x05A0 / 8;
    if (!m.reflection())
        return refused(c, 0x0510u);
    m.S.i = 255.0f;
    return endProgram(c, 0x0510u);
}

const uint32_t kRanges[] = {0x0000u, 0x0060u, 0x00a0u, 0x01f8u, 0x0500u, 0x07f8u, 0x0800u, 0x08a0u, 0x0aa8u, 0x0ce0u};
const Program kPrograms[] = {
    {0x3134ef083e4a6124ull, 0x0160u, kRanges, 5u, entry0160, "map native:0160"},
    {0x3134ef083e4a6124ull, 0x01b0u, kRanges, 5u, entry01b0, "map native:01b0"},
    {0x3134ef083e4a6124ull, 0x0510u, kRanges, 5u, entry0510, "map native:0510"},
};
const bool kRegistered = registerNativePrograms(kPrograms, sizeof(kPrograms) / sizeof(kPrograms[0]));
}
