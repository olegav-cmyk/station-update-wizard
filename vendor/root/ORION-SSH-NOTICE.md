# Orion 64-bit SSH package

These files are unmodified binaries from Alpine Linux v3.24 main (aarch64), pinned
for the Station 3 (Orion) experimental SSH installer. They are executed through
`/data/dropbear-pkg/lib/ld-musl-aarch64.so.1 --library-path /data/dropbear-pkg/lib`
so they do not depend on the station's own shared libraries.

- dropbear / dropbearkey — Alpine `dropbear-2026.95-r0`, MIT,
  https://matt.ucc.asn.au/dropbear/dropbear.html
  APK SHA-256: aa0e476dce7284572dbd1b313e7b9d93e02ec8ee6fcb987fe9876e4b621a9988
- ld-musl-aarch64.so.1 — Alpine `musl-1.2.6-r3`, MIT, https://musl.libc.org/
  APK SHA-256: 2e17864102278d9049c3a56f1bceed9e8cf287065617e579325123443daed8a5
- libutmps.so.0.1 — Alpine `utmps-libs-0.1.3.3-r0`, ISC,
  https://skarnet.org/software/utmps/
  APK SHA-256: d6487b6f260728969191314f6706d4cc62527370e757ec3ac6f7fee8ed38cf88
- libskarnet.so.2.15 — Alpine `skalibs-libs-2.15.0.0-r0`, ISC,
  https://skarnet.org/software/skalibs/
  APK SHA-256: 7ea58fb512067402b519079fcce8a48381eb2b9c690341c4a017aa15f719c198
- libz.so.1 — Alpine `zlib-1.4-r0`, Zlib, https://zlib.net/
  APK SHA-256: d3e30d012a3445222b0b4a28f1d4d97ce67387f8b48561921111696da174f0de

The library files above are stored under their SONAMEs; APK symlinks point to
the same file contents. `S99zdropbear` is a Station Wizard script, not upstream.

Copyright notices and license texts:

- Dropbear: Copyright (c) 2002-2026 Matt Johnston; see `DROPBEAR-LICENSE` in this
  directory (MIT-style Dropbear license).
- musl: Copyright (c) 2005-2020 Rich Felker and contributors, MIT.

  Permission is hereby granted, free of charge, to any person obtaining a copy of
  this software and associated documentation files (the "Software"), to deal in
  the Software without restriction, including without limitation the rights to
  use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
  the Software, and to permit persons to whom the Software is furnished to do so,
  subject to the following conditions: The above copyright notice and this
  permission notice shall be included in all copies or substantial portions of
  the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
  EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
  MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO
  EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES
  OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE,
  ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
  DEALINGS IN THE SOFTWARE.
- skalibs and utmps: Copyright (c) Laurent Bercot, ISC.

  Permission to use, copy, modify, and/or distribute this software for any purpose
  with or without fee is hereby granted, provided that the above copyright notice
  and this permission notice appear in all copies. THE SOFTWARE IS PROVIDED "AS IS"
  AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH REGARD TO THIS SOFTWARE INCLUDING
  ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE
  AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR
  ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN
  AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN
  CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
- zlib: Copyright (C) 1995-2024 Jean-loup Gailly and Mark Adler, Zlib license.

  This software is provided 'as-is', without any express or implied warranty. In
  no event will the authors be held liable for any damages arising from the use of
  this software. Permission is granted to anyone to use this software for any
  purpose, including commercial applications, and to alter it and redistribute it
  freely, subject to the following restrictions: 1. The origin of this software
  must not be misrepresented; you must not claim that you wrote the original
  software. If you use this software in a product, an acknowledgment in the
  product documentation would be appreciated but is not required. 2. Altered
  source versions must be plainly marked as such, and must not be misrepresented
  as being the original software. 3. This notice may not be removed or altered
  from any source distribution.
