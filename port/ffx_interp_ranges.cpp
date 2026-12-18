// Guest code the EE interpreter may run when no recompiled function exists:
// the scene-module window (all 579 disc folder 0x11 modules are linked at 0x1B00000;
// the game heap ends at 0x1F00000) and the boot ELF's .text, as a safety net
// for functions the static analysis missed. Operations: ffx_interp_ops_*.cpp
// (scripts/build-interp-ops.py).
#include "runtime/ps2_interpreter.h"

namespace
{
const bool kModuleWindow = ps2_interp::addRange(0x01B00000u, 0x01F00000u);
const bool kBootText = ps2_interp::addRange(0x00100000u, 0x002FD55Cu);
}
