; High Speed USB (480 Mbit/s) for CyDrums 1.1.84, on top of multitrack.s (either mode). Assembled with GNU as for
; tic6x and placed over unreferenced usblib host-mode driver functions (0xC25453E0-0xC2545880; the fetch packets
; holding the end of USBHostResume and the start of the INDEX helper at 0xC2545898, which USBFIFOConfigSet calls,
; stay as they are). See README.md here, "High Speed".
;
; The stock USB stack already supports High Speed: usb_dcd_init (0xC24FD980) clears POWER.HSEN (0xC25F9364,
; POWER &= 0xDF) only when its third argument is 0. The MSC (card reader) init passes 1; the composite (audio +
; MIDI) init passes 0. The builder changes that one constant (0xC25A6872) so the controller keeps HSEN at its
; reset value and negotiates High Speed. The stock composite class already answers GET_DESCRIPTOR(DEVICE_QUALIFIER)
; from 0xC2684018. What this file adds:
;   hs_usb_start    the descriptor fields that are the same at both speeds, and the SOF tick hook;
;   hs_config_size  the fields that depend on the negotiated speed, set each time the host reads the
;                   configuration descriptor (POWER.HSMODE is valid by then), so a link that falls back to Full
;                   Speed (a full-speed hub, or a failed chirp) gets the stock values;
;                   In multitrack mode it also picks the section list: at High Speed the stock one, so the
;                   computer -> unit stream (interface 1 alternate setting 1) is offered beside the 10-channel
;                   input; at Full Speed mt_usb_start's, without it (it doesn't fit in the periodic budget);
;   hs_sof_tick     the audio clock trim counts usblib SOF ticks and measures once per 1000 (0xC25D5564 ->
;                   0xC25ACC58). At High Speed SOF comes every 125 us microframe, with the same frame number 8
;                   times; this passes the tick on only when FRAME changes, so it stays 1 ms at either speed.
;
; Calling convention (C6000 EABI): arguments A4, B4, A6, B6; return A4; return address B3; A10-A15 and B10-B13
; callee-saved. Nothing here writes B14. Delay slots are written out: loads 4, branches 5. One operand per cycle
; may cross from each register file to the other (the 1X and 2X paths); GNU as doesn't check that and neither
; does c6sim, so the builder refuses an execute packet that uses one path twice (cross_path_conflicts).

        ; Branch targets, absolute (the builder passes them to the linker with --defsym):
        ; MT_USB_START  mt_usb_start (multitrack.s), which runs the stock usb_composite_start
        ; CFG_SIZE      0xC25B49A0  USBDCDConfigDescGetSize(psConfig)
        ; STOCK_TICK    0xC25D5564  the composite's SOF tick handler (1000 ticks -> clock trim measurement)
        ; STOCK_PUT     0xC2545A68  usblib USBEndpointDataPut;  STOCK_GET  0xC2545AC0  USBEndpointDataGet
        ; SLOT5         0xC25990D8  TrackSound::VoiceTrack slot 5: track gain, in place
        .equ    POWER,      0x01E00401      ; MUSB POWER: bit 4 HSMODE (read-only), bit 5 HSEN
        .equ    FRAME,      0x01E0040C      ; MUSB FRAME: frame number of the last SOF (11 bits)
        .equ    DEV_DESC,   0xC2683AD0      ; composite device descriptor (bcdUSB at +2)
        .equ    QUALIFIER,  0xC2684018      ; composite device qualifier (bcdUSB +2, class / subclass / protocol +4)
        .equ    EP82,       0xC26840A8      ; endpoint 0x82, iso IN (bInterval at +6)
        .equ    EP01,       0xC26840B8      ; endpoint 0x01, iso OUT (bInterval at +6)
        .equ    EP83,       0xC26840F8      ; endpoint 0x83, MIDI bulk IN (wMaxPacketSize at +4)
        .equ    EP03,       0xC2684108      ; endpoint 0x03, MIDI bulk OUT (wMaxPacketSize at +4)
        .equ    TICK_SLOT,  0xC243019C      ; usblib's SOF tick handler table (0xC2430198), slot 1
        .equ    ACTIVE,     0xC23EC2E1      ; multitrack.s's latched mode byte (1 multitrack, 0 stereo)
        .equ    LAST_FRAME, 0xC23EC2E2      ; padding after it
        .equ    STATE,      0xC23EC2D4      ; multitrack.s's packet state: +0 write index (ACTIVE is +13)
        .equ    PACKETS,    0xC23EAAD4      ; its six 960-byte packets
        .equ    RS_INDEX,   0x11F01268      ; the output stage's interpolator: 96 source frame indices (int32)
        .equ    RS_COEF,    0x11F013E8      ; and 96 coefficient pairs (float c0, c1)
        .equ    IN_ON,      872             ; B14 + 872: interface 2 (unit -> computer) alternate setting
        .equ    CFG_HDR,    0xC2684FC8      ; the composite's tConfigHeader: section count (byte), list pointer (+4)
        .equ    SECTIONS,   0xC267F188      ; its section list (27 tConfigSection pointers; 22 after mt_usb_start)
        .equ    CFG_DESC,   0xC26840C8      ; configuration descriptor (wTotalLength at +2)
        .equ    ISO_ASYNC,    0x05          ; endpoint bmAttributes (+3): isochronous, asynchronous
        .equ    ISO_ADAPTIVE, 0x09          ;   isochronous, adaptive

        .text
        .global hs_usb_start, hs_config_size, hs_sof_tick, hs_fifo_put, hs_fifo_get, hs_tap

; ---------------------------------------------------------------------------------------------------------
; hs_usb_start: replaces the branch in the usb_composite_start thunk (0xC25EF988). Runs mt_usb_start (stock start,
; then the multitrack edits), then sets bcdUSB 2.00 in the device descriptor and the qualifier, class 0 in the
; qualifier (as in the device descriptor; the stock qualifier says 1.10, class 1 / 1), and replaces the stock
; SOF tick handler with hs_sof_tick. The start can run again after a stop; all of this is idempotent. A4 (the
; start's result) is passed back unchanged.
hs_usb_start:
        stw     .D2T2   b3, *b15--(8)
        callp   .S2     MT_USB_START, b3
        mvkl    .S1     DEV_DESC, a5
        mvkh    .S1     DEV_DESC, a5
        mvk     .S1     0x200, a6
        sth     .D1T1   a6, *+a5(2)         ; device: bcdUSB 2.00
        mvkl    .S1     QUALIFIER, a5
        mvkh    .S1     QUALIFIER, a5
        zero    .L1     a7
        sth     .D1T1   a6, *+a5(2)         ; qualifier: bcdUSB 2.00
        sth     .D1T1   a7, *+a5(4)         ; bDeviceClass, bDeviceSubClass 0
        stb     .D1T1   a7, *+a5(6)         ; bDeviceProtocol 0
        mvkl    .S1     TICK_SLOT, a5
        mvkh    .S1     TICK_SLOT, a5
        ldw     .D1T1   *a5, a8             ; the handler the stock start registered
        mvkl    .S2     STOCK_TICK, b5
        mvkh    .S2     STOCK_TICK, b5
        mvkl    .S2     hs_sof_tick, b6
        mvkh    .S2     hs_sof_tick, b6
        ldw     .D2T2   *++b15(8), b3
        nop     4
        cmpeq   .L1X    a8, b5, a1
  [a1]  stw     .D1T2   b6, *a5             ; only over the stock handler
        bnop    .S2     b3, 5

; ---------------------------------------------------------------------------------------------------------
; hs_config_size(psConfig): replaces the tail call of USBDCDConfigDescGetSize in usblib's GET_DESCRIPTOR
; (CONFIGURATION) handler (0xC24FC994). Sets the speed-dependent fields from POWER.HSMODE, then runs the stock
; function with the same arguments and return address:
;                      Full Speed (stock)    High Speed
;   iso bInterval      1 (1 frame, 1 ms)     4 (2^3 microframes, 1 ms)
;   bulk packet size   64                    512 (the only size USB 2.0 allows for high-speed bulk)
; and, in multitrack mode only (the mode byte mt_usb_start latched), the section list:
;   Full Speed: mt_usb_start's 22 sections (191 bytes), without interface 1 alternate setting 1: the
;               computer -> unit stream doesn't fit beside the 10-channel one in the full-speed periodic budget;
;   High Speed: HS_SECTIONS, the stock 27 (234 bytes), so the computer -> unit stream is back. Its format is
;               HS_FORMAT, a 2-channel copy of the stock format descriptor, since mt_usb_start made the shared
;               one (0xC2684008, interface 2's) 10 channels.
; SYNC TYPE: also in multitrack mode only, the iso endpoints' synchronization type. The stock pair is 0x82
; asynchronous (0x05) and 0x01 adaptive (0x09). Apple's USB audio driver infers each stream's clock from its
; rates and sync type (TN3190), so it puts these two on two clocks and publishes two devices: 10 inputs and 2
; outputs. At High Speed, where both streams are offered, 0x82 keeps the stock asynchronous type and 0x01 is
; declared asynchronous too (0x05), so both streams carry the same type and rates. There is no feedback endpoint:
; the host sends 48 frames per 1 ms frame at 48 kHz, as it did for the adaptive output, and the input's fixed
; 48-frame packets give it nothing different to follow. (An earlier build declared both synchronous, 0x0D, which
; also gave one device.) The transfer type (iso) is unchanged, so USBDeviceConfig sets the same FIFOs. At Full
; Speed the stock values are written back.
; The endpoints' FIFOs and packet sizes are set from these bytes on SET_CONFIGURATION (USBDeviceConfig), which the
; host sends after reading the descriptor; SET_INTERFACE looks the alternate settings up in the same list. The
; header is the composite's; in another class (CARD READER) this handler gets that class's own header in A4, and
; the composite's isn't in use.
hs_config_size:
        mvkl    .S1     POWER, a3
        mvkh    .S1     POWER, a3
        ldbu    .D1T1   *a3, a5
        mvkl    .S2     ACTIVE, b5
        mvkh    .S2     ACTIVE, b5
        ldbu    .D2T2   *b5, b0             ; the latched mode: 1 multitrack, 0 stereo
        mvkl    .S1     EP82, a8
        mvkh    .S1     EP82, a8
        mvk     .S1     1, a6               ; Full Speed: bInterval 1
        mvk     .S1     64, a7              ; Full Speed: 64-byte bulk packets
        extu    .S1     a5, 27, 31, a1      ; HSMODE (bit 4)
        mvkl    .S2     SECTIONS, b7        ; Full Speed: mt_usb_start's list
        mvkh    .S2     SECTIONS, b7
        mvk     .S2     22, b6
        mvk     .S2     191, b8
  [a1]  mvk     .S1     4, a6               ; High Speed: bInterval 4
  [a1]  mvk     .S1     512, a7             ; High Speed: 512-byte bulk packets
  [a1]  mvkl    .S2     HS_SECTIONS, b7     ; High Speed: the stock list, with HS_FORMAT
  [a1]  mvkh    .S2     HS_SECTIONS, b7
  [a1]  mvk     .S2     27, b6
  [a1]  mvk     .S2     234, b8
        mvk     .S2     ISO_ASYNC, b2       ; 0x82 asynchronous at both speeds (stock)
        mvk     .S2     ISO_ADAPTIVE, b9    ; Full Speed: 0x01 adaptive (stock; not in the 22-section list)
  [a1]  mvk     .S2     ISO_ASYNC, b9       ; High Speed: 0x01 asynchronous too, one clock (see SYNC TYPE above)
        stb     .D1T1   a6, *+a8(6)                     ; endpoint 0x82
        stb     .D1T1   a6, *+a8(EP01 - EP82 + 6)       ; endpoint 0x01
  [b0]  stb     .D1T2   b2, *+a8(3)                     ; endpoint 0x82: bmAttributes
  [b0]  stb     .D1T2   b9, *+a8(EP01 - EP82 + 3)       ; endpoint 0x01: bmAttributes
  [b0]  sth     .D1T2   b8, *+a8(CFG_DESC + 2 - EP82)   ; wTotalLength
        mvkl    .S1     CFG_HDR, a9
        mvkh    .S1     CFG_HDR, a9
  [b0]  stb     .D1T2   b6, *a9                         ; section count
  [b0]  stw     .D1T2   b7, *+a9(4)                     ; section list
        addk    .S1     EP83 - EP82, a8
        sth     .D1T1   a7, *+a8(4)                     ; endpoint 0x83
        sth     .D1T1   a7, *+a8(EP03 - EP83 + 4)       ; endpoint 0x03
        b       .S2     CFG_SIZE            ; tail call: A4 and B3 as the caller set them
        nop     5

; ---------------------------------------------------------------------------------------------------------
; hs_sof_tick(instance, ms): SOF tick handler slot 1, in place of the stock one. Passes the tick on to the stock
; handler only when the frame number has changed since the last call: every SOF at Full Speed, every eighth
; (one per 1 ms frame) at High Speed if the controller raises SOF for each microframe.
hs_sof_tick:
        mvkl    .S1     FRAME, a3
        mvkh    .S1     FRAME, a3
        ldhu    .D1T1   *a3, a5
        mvkl    .S1     LAST_FRAME, a6
        mvkh    .S1     LAST_FRAME, a6
        ldhu    .D1T1   *a6, a7
        nop     4
        cmpeq   .L1     a5, a7, a1
  [a1]  bnop    .S2     b3, 5               ; the same frame: a microframe SOF
        sth     .D1T1   a5, *a6
        b       .S2     STOCK_TICK          ; tail call: A4, B4 and B3 unchanged
        nop     5

; ---------------------------------------------------------------------------------------------------------
; FIFO LOAD. usblib moves endpoint data through the MUSB FIFO register one byte per access (USBEndpointDataPut
; 0xC2545A68, USBEndpointDataGet 0xC2545AC0), and each access goes out over the peripheral bus, where the CPU
; waits for it. In multitrack mode that is 960 writes per ms for the 10-channel input, five times the stereo
; count, plus 192 reads per ms once the computer -> unit stream runs. The FIFO register takes 32-bit accesses
; (the Linux musb driver loads the same controller, on the OMAP-L138, that way), so these two do the same work in
; words and finish the last 1-3 bytes one at a time: 240 writes and 48 reads per ms. They replace only the two
; audio class calls (usb_audio_packet_send 0xC257F828 and the audio packet read 0xC257F508), whose endpoints are
; never 0. In stereo mode (ACTIVE = 0) both branch to the stock function, unchanged.
;
; hs_fifo_put(base, endpoint, data, size): as USBEndpointDataPut, -1 while TXPKTRDY is still set, else 0.
hs_fifo_put:
        mvkl    .S1     ACTIVE, a3
        mvkh    .S1     ACTIVE, a3
        ldbu    .D1T1   *a3, a0             ; the latched mode
        add     .L2X    b4, a4, b5
        addk    .S2     0x102, b5           ; TXCSRL of the endpoint
        ldbu    .D2T2   *b5, b5
        shru    .S2     b4, 2, b7
  [!a0] b       .S1     STOCK_PUT           ; stereo: the stock function (arguments untouched below)
||      add     .L2X    b7, a4, b7
        addk    .S2     0x20, b7            ; FIFO register: base + 0x20 + 4 * endpoint number
||      and     .L1X    3, b6, a1           ; bytes after the last whole word
        shru    .S2     b6, 2, b1           ; whole words
        and     .L2     1, b5, b0           ; TXPKTRDY
        nop     2
  [b0]  bnop    .S2     b3, 5               ; the last packet is still waiting: -1, as stock
||[b0]  mvk     .L1     -1, a4
  [!b1] b       .S1     pbytes
        nop     5
ploop:  ldnw    .D1T1   *a6++, a7
||      sub     .L2     b1, 1, b1
  [b1]  b       .S2     ploop
        nop     3
        stw     .D2T1   a7, *b7
        nop     1
pbytes:
  [!a1] bnop    .S2     b3, 5
||[!a1] mvk     .L1     0, a4
pbloop: ldbu    .D1T1   *a6++, a7
||      sub     .L1     a1, 1, a1
  [a1]  b       .S1     pbloop
        nop     3
        stb     .D2T1   a7, *b7
        nop     1
        bnop    .S2     b3, 5
||      mvk     .L1     0, a4

; hs_fifo_get(base, endpoint, data, *size): as USBEndpointDataGet. No packet (RXPKTRDY clear): *size = 0, -1.
; Else reads min(RXCOUNT, *size) bytes, stores that count in *size, and returns 0.
hs_fifo_get:
        mvkl    .S1     ACTIVE, a3
        mvkh    .S1     ACTIVE, a3
        ldbu    .D1T1   *a3, a0             ; the latched mode
        add     .L2X    b4, a4, b5
||      mv      .L1X    b6, a8
        addk    .S2     0x106, b5           ; RXCSRL of the endpoint
||      shru    .S1X    b4, 2, a9
        ldhu    .D2T2   *b5, b8             ; RXCSR
||      ldw     .D1T1   *a8, a5             ; the caller's buffer size
        ldhu    .D2T2   *+b5(2), b9         ; RXCOUNT
||      add     .L1     a4, a9, a9
  [!a0] b       .S2     STOCK_GET           ; stereo: the stock function (arguments untouched below)
||      addk    .S1     0x20, a9            ; FIFO register
        nop     2
        and     .L2     1, b8, b0           ; RXPKTRDY
        cmpltu  .L2X    b9, a5, b2          ; RXCOUNT < size
  [b2]  mv      .S2     b9, b1
||[!b2] mv      .L2X    a5, b1              ; bytes to read
  [!b0] bnop    .S2     b3, 5               ; no packet: *size = 0, -1, as stock
||[!b0] mvk     .L1     -1, a4
||[!b0] stw     .D2T2   b0, *b6
        stw     .D2T2   b1, *b6
||      shru    .S2     b1, 2, b1           ; whole words
||      and     .L1X    3, b1, a1           ; and the bytes after them
  [!b1] b       .S1     gbytes
||      mv      .L2X    a9, b7
        nop     5
gloop:  ldw     .D2T1   *b7, a7
||      sub     .L2     b1, 1, b1
  [b1]  b       .S2     gloop
        nop     3
        stnw    .D1T1   a7, *a6++
        nop     1
gbytes:
  [!a1] bnop    .S2     b3, 5
||[!a1] mvk     .L1     0, a4
gbloop: ldbu    .D2T1   *b7, a7
||      sub     .L1     a1, 1, a1
  [a1]  b       .S1     gbloop
        nop     3
        stb     .D1T1   a7, *a6++
        nop     1
        bnop    .S2     b3, 5
||      mvk     .L1     0, a4

; ---------------------------------------------------------------------------------------------------------
; hs_tap(VoiceTrack *this, block *b): VoiceTrack slot 5 in High Speed builds, in place of multitrack.s's mt_tap.
; The same work with the same float operations in the same order, so the same bits (see mt_tap):
;     for i in 0..95:  x = mono[index[i]] * 16383.5;  out[i] = c0[i] * last + c1[i] * x;  last = x
; mt_tap waits out every latency of one frame before the next (about 28 cycles a frame). This takes four frames
; per pass, 31 cycles, and overlaps their loads and products. Frame k + 1's c0 term uses frame k's x, which the
; same pass has ready by then; `last` carries the fourth frame's x to the next pass. Registers: indices
; a16-a17 / b16-b17, coefficients a19:a18 (frame 0), b19:b18 (1), a21:a20 (2), b21:b20 (3), x a22, a23, b22,
; b23, products and sums a24-a27, b24-b27.
hs_tap:
        stw     .D2T2   b3, *b15--(8)
        stw     .D2T1   a10, *+b15(4)
        mv      .L1     a4, a10
        callp   .S2     SLOT5, b3
        mvkl    .S1     STATE, a3
        mvkh    .S1     STATE, a3
        ldbu    .D1T1   *+a3(13), a2        ; ACTIVE
        ldw     .D2T2   *+b14(IN_ON), b0    ; interface 2 on
        ldw     .D1T1   *+a10(52), a5       ; track index
        ldw     .D1T1   *a3, a7             ; write index
        mvkl    .S1     RS_INDEX, a4
        mvkh    .S1     RS_INDEX, a4
        mvkl    .S2     0x467FFE00, b7      ; 16383.5f: (L + R) / 2 * 32767
        mvkh    .S2     0x467FFE00, b7
        cmpgtu  .L1     8, a5, a1           ; tracks 0-7 only
  [!a1] mvk     .L1     0, a2
  [!b0] mvk     .L1     0, a2
  [!a2] bnop    .S1     htdone, 5
        shl     .S1     a7, 10, a9          ; write * 960
        shl     .S1     a7, 6, a16
        sub     .L1     a9, a16, a9
        add     .L1     a3, a9, a8
        addah   .D1     a8, a5, a8          ; + 2 * index
        addk    .S1     4 - (STATE - PACKETS), a8   ; frame 0's sample: PACKETS + write * 960 + 4 + 2 * index
        subaw   .D1     a3, 8, a7           ; LAST: one float per track, at STATE - 32
        addaw   .D1     a7, a5, a7
        ldw     .D1T1   *a7, a9             ; last
||      mv      .L2X    a4, b4
        addk    .S2     8, b4               ; indices of frames 2 and 3
||      mv      .L1     a4, a5
        addk    .S1     RS_COEF - RS_INDEX, a5      ; coefficients of frame 0 (then 2)
||      addad   .D1     a10, 10, a6         ; this + 80: gain * (L + R), 64 frames
        add     .L2X    8, a5, b5           ; frame 1 (then 3)
        mv      .L2X    a8, b8              ; (one A -> B cross path per cycle: not beside the add)
        addk    .S2     20, b8              ; frame 1's sample (frame 0 + 20 bytes)
||      mv      .L2X    a6, b6
        mvk     .S2     22, b1              ; 24 passes (BDEC runs the body N + 2 times)
htloop: lddw    .D1T1   *a4++[2], a17:a16   ; 0: index[0], index[1]
||      lddw    .D2T2   *b4++[2], b17:b16   ;    index[2], index[3]
        lddw    .D1T1   *a5++[2], a19:a18   ; 1: c1:c0 of frames 0 and 1
||      lddw    .D2T2   *b5++[2], b19:b18
        lddw    .D1T1   *a5++[2], a21:a20   ; 2: frames 2 and 3
||      lddw    .D2T2   *b5++[2], b21:b20
        nop     2
        ldw     .D1T1   *+a6[a16], a22      ; 5: x0, x2
||      ldw     .D2T2   *+b6[b16], b22
        ldw     .D1T1   *+a6[a17], a23      ; 6: x1, x3
||      ldw     .D2T2   *+b6[b17], b23
        mpysp   .M1     a18, a9, a24        ; 7: c0 * last (frame 0)
        nop     2
        mpysp   .M1X    a22, b7, a22        ; 10: x0, x2 scaled
||      mpysp   .M2     b22, b7, b22
        mpysp   .M1X    a23, b7, a23        ; 11: x1, x3 scaled
||      mpysp   .M2     b23, b7, b23
        nop     2
        mpysp   .M1     a19, a22, a25       ; 14: c1 * x0;  frame 1: c0 * x0
||      mpysp   .M2X    b18, a22, b24
        mpysp   .M1     a20, a23, a26       ; 15: frame 2: c0 * x1;  frame 1: c1 * x1
||      mpysp   .M2X    b19, a23, b25
        mpysp   .M1X    a21, b22, a27       ; 16: frame 2: c1 * x2;  frame 3: c0 * x2
||      mpysp   .M2     b20, b22, b26
        mpysp   .M2     b21, b23, b27       ; 17: frame 3: c1 * x3;  last = x3
||      mv      .L1X    b23, a9
        addsp   .L1     a24, a25, a24       ; 18-21: the four sums
        addsp   .L2     b24, b25, b24
        addsp   .L1     a26, a27, a26
        addsp   .L2     b26, b27, b26
        spint   .L1     a24, a24            ; 22-25: round, saturate to 32 bits
        spint   .L2     b24, b24
        spint   .L1     a26, a26
        spint   .L2     b26, b26
||      bdec    .S2     htloop, b1
        spack2  .S1     a24, a24, a24       ; 26-29: saturate to 16 bits, and store (frame stride 20 bytes)
        spack2  .S2     b24, b24, b24
||      sth     .D1T1   a24, *a8
        spack2  .S1     a26, a26, a26
||      sth     .D2T2   b24, *b8
        spack2  .S2     b26, b26, b26
||      sth     .D1T1   a26, *+a8[20]
        sth     .D2T2   b26, *+b8[20]       ; 30
||      addk    .S1     80, a8
||      addk    .S2     80, b8
        stw     .D1T1   a9, *a7
htdone: ldw     .D2T1   *+b15(4), a10
        ldw     .D2T2   *++b15(8), b3
        nop     4
        bnop    .S2     b3, 5

; ---------------------------------------------------------------------------------------------------------
; Data (read only). The stock section list (0xC267F188 as usb_composite_start leaves it; the tConfigSection
; structs are the image's own, filled from its copy table at boot), with section 10, interface 1's format,
; pointing at HS_FORMAT_SECTION. mt_usb_start moves the stock list in place, so this keeps it whole.
        .p2align 3
HS_FORMAT_SECTION:
        .short  11, 0                       ; tConfigSection: size, then (+4) the bytes
        .long   HS_FORMAT
HS_FORMAT:                                  ; type I format, as the stock 0xC2684008: PCM, 2 channels, 2-byte
        .byte   0x0B, 0x24, 0x02, 0x01, 0x02, 0x02, 0x10, 0x01, 0x80, 0xBB, 0x00   ; subframes, 16 bits, 48 kHz
        .p2align 2
HS_SECTIONS:
        .long   0xC26ACD48, 0xC26ABB68, 0xC2684FF0, 0xC2684FD8   ; configuration; interface 0, AC header,
        .long   0xC2684FE0, 0xC2684FD0, 0xC2684FE8               ;   terminals 3, 4, 5, 6
        .long   0xC26ABB70, 0xC26ABB78, 0xC2685000               ; interface 1 alt 0, alt 1, AS general,
        .long   HS_FORMAT_SECTION, 0xC26ABB98, 0xC2685020        ;   format (2 ch), endpoint 0x01, AS endpoint
        .long   0xC26ABB80, 0xC26ABB88, 0xC2685010               ; interface 2 alt 0, alt 1, AS general,
        .long   0xC2685008, 0xC26ABB90, 0xC2685018               ;   format (0xC2684008, 10 ch), endpoint 0x82
        .long   0xC26ACD80, 0xC2685090, 0xC2685098, 0xC26850A0   ; interface 3 (MIDI): MS header, jacks,
        .long   0xC26ACD78, 0xC2685088, 0xC26ACD70, 0xC2685080   ;   endpoints 0x03, 0x83
