; Multitrack USB audio for CyDrums 1.1.84: the stereo mix plus each of the 8 drum tracks (mono, before the
; effects) to the computer, as one 10-channel, 16-bit, 48 kHz input. Assembled with GNU as for tic6x and placed
; over the unreferenced usb_audio_read_channels (0xC254A680-0xC254A920; the first 20 bytes of that function share
; a fetch packet with the end of usb_audio_push and stay as they are). See README.md here and
; docs/01-platform-map.md, "Multitrack USB output for CyDrums 1.1.84".
;
; MODE is the code toggle (the builder's --mode): 1 = multitrack (10 channels to the computer; the
; computer -> unit stream is dropped here, and highspeed.s offers it again on a High Speed link), 0 = stereo (the stock interface: 2 channels each way). mt_usb_start latches it into
; ACTIVE once, when the USB device starts; everything else reads ACTIVE. With ACTIVE = 0 every hooked path
; branches to the stock code, unchanged.
;
; Calling convention (C6000 EABI): arguments A4, B4, A6, B6; return A4; return address B3; A10-A15 and B10-B13
; callee-saved. Nothing here writes B14. Delay slots are written out: loads 4, MPYSP / ADDSP / SPINT 3,
; branches 5.

        .ifndef MODE
        .equ    MODE, 1
        .endif

        ; Branch targets, absolute (the builder passes them to the linker with --defsym):
        ; SEND       0xC257F7E8  usb_audio_packet_send(device, buffer, bytes, 1)
        ; STOCK_PUSH 0xC254A4E0  usb_audio_push
        ; STOCK_TX   0xC2549C40  usb_audio_tx_next
        ; USB_START  0xC25D562C  usb_composite_start (runs once; guarded by B14 + 1188)
        ; SLOT5      0xC25990D8  TrackSound::VoiceTrack slot 5: track gain, in place
        .equ    PACKETS,    0xC23EAAD4      ; g_usb_audio_tx_packets, 6144 bytes
        .equ    STATE,      0xC23EC2D4      ; +0 write index, +4 read index, +8 fill (stock only), +12 ready byte
        .equ    ACTIVE_OFF, 13              ; +13: padding after the ready byte, used for the latched mode
        ; STATE - 32: mt_tap's interpolator state, one float per track. That is in the last 384 bytes of the
        ; ring, which the six 960-byte packets don't use.
        .equ    RS_INDEX,   0x11F01268      ; output stage's interpolator: 96 source frame indices (int32)
        .equ    RS_COEF,    0x11F013E8      ; and 96 coefficient pairs (float c0, c1)
        .equ    IN_ON,      872             ; B14 + 872: interface 2 (unit -> computer) alternate setting
        .equ    DEVICE,     0xC269FC6C      ; the audio device instance
        .equ    SECTIONS,   0xC267F188      ; g_usb_config_sections, 27 tConfigSection pointers
        .equ    CFG_HDR,    0xC2684FC8      ; its tConfigHeader: section count (byte), sections pointer
        .equ    CFG_DESC,   0xC26840C8      ; configuration descriptor (wTotalLength at +2)
        .equ    EP82_DESC,  0xC26840A8      ; endpoint 0x82 (wMaxPacketSize at +4)
        .equ    IT5_DESC,   0xC2683F70      ; input terminal 5, the unit's output path (bNrChannels at +7)
        .equ    FMT_DESC,   0xC2684008      ; type I format, shared by both streaming interfaces (bNrChannels +4)

        .equ    CHANNELS,   10              ; stereo mix + 8 tracks
        .equ    FRAME,      20              ; bytes per frame (10 x int16)
        .equ    PACKET,     960             ; 48 frames, 1 ms
        .equ    SLOTS,      6               ; packets in the ring: three 96-frame blocks
        .equ    MAXPACKET,  980             ; 49 frames, as the stock 196 is for 2 channels
        .equ    TOTAL,      191             ; 234 - the 43 bytes of interface 1 alternate setting 1

        .text
        .global mt_usb_start, mt_push, mt_tx_next, mt_tap

; ---------------------------------------------------------------------------------------------------------
; mt_usb_start: replaces the branch in the usb_composite_start thunk (0xC25EF988). Runs the stock start, which
; fills the descriptor sections, then latches MODE and, in multitrack mode, edits the descriptor in RAM before
; the host can read it. The start's return value (A4) is passed back unchanged.
mt_usb_start:
        stw     .D2T2   b3, *b15--(8)
        callp   .S2     USB_START, b3
        mvkl    .S1     STATE, a5
        mvkh    .S1     STATE, a5
        mvk     .L1     MODE, a0
        stb     .D1T1   a0, *+a5(ACTIVE_OFF)
        ldw     .D2T2   *++b15(8), b3
        ; Drop interface 1 alternate setting 1 (sections 8-12: interface, AS general, format, endpoint 0x01, AS
        ; endpoint) by moving sections 13-26 down to 8-21. Interface 1 keeps alternate setting 0, so the
        ; interface numbers and the audio control header stay as they are. The set-up fills the load's delay
        ; slots; it writes registers only, so it is harmless in stereo mode.
        mvkl    .S1     SECTIONS + 52, a6
        mvkh    .S1     SECTIONS + 52, a6
        subaw   .D1     a6, 5, a9           ; SECTIONS + 32
        mvk     .S2     12, b1              ; 14 words (BDEC runs the body N + 2 times)
  [!a0] bnop    .S2     b3, 5               ; stereo: the stock descriptor stays
copy:   ldw     .D1T1   *a6++, a7
||      bdec    .S2     copy, b1
        nop     4
        stw     .D1T1   a7, *a9++

        mvkl    .S1     IT5_DESC, a6
        mvkh    .S1     IT5_DESC, a6
        mvk     .S1     CHANNELS, a7
        stb     .D1T1   a7, *+a6(7)         ; terminal 5: 10 channels (wChannelConfig stays L, R)
        addk    .S1     FMT_DESC - IT5_DESC, a6
        stb     .D1T1   a7, *+a6(4)         ; format: 10 channels
        addk    .S1     EP82_DESC - FMT_DESC, a6
        mvk     .S1     MAXPACKET, a7
        sth     .D1T1   a7, *+a6(4)         ; endpoint 0x82: 980 bytes
        mvk     .S1     TOTAL, a7
        sth     .D1T1   a7, *+a6(CFG_DESC + 2 - EP82_DESC)   ; wTotalLength
        addk    .S1     CFG_HDR - EP82_DESC, a6
        mvk     .S1     22, a7
        stb     .D1T1   a7, *a6             ; 22 sections
||      bnop    .S2     b3, 5

; ---------------------------------------------------------------------------------------------------------
; mt_push(float *block): replaces the branch in the usb_audio_push thunk (0xC25EF948), called once per 96-frame
; block after the mix with L[96] then R[96]. The track channels of this block's two packets were written by
; mt_tap during the block; this adds the mix, publishes the packets and clears the next block's packets.
;
; Ring guard. The sender takes one packet per 1 ms poll and sends a zero-length packet when none is queued, which
; leaves the ring one packet deeper for good. So after a late block (a pattern change, say), more packets wait
; at each push. Six slots hold at most two queued blocks: with more than one block (two packets) still queued
; here, publishing would put the next block's clear and taps over packets not yet sent, and the computer would
; get those packets cleared or half rewritten. So the read index moves to leave exactly one block queued,
; dropping the oldest packets (1 or 2 ms, once). The sender, in the USB interrupt, only ever moves the read
; index on by one per 1 ms; if it runs between the load and the store here, the store still only moves the
; read index forward.
mt_push:
        mvkl    .S1     STATE, a3
        mvkh    .S1     STATE, a3
        ldbu    .D1T1   *+a3(ACTIVE_OFF), a0
        ldw     .D2T2   *+b14(IN_ON), b1
        ldw     .D1T1   *a3, a7             ; write index (0, 2 or 4)
        ldw     .D1T1   *+a3(4), a5         ; read index (the sender's)
        mvkl    .S2     0x46FFFE00, b7      ; 32767.0f
        mvkh    .S2     0x46FFFE00, b7
  [!a0] bnop    .S1     STOCK_PUSH, 5       ; stereo: the stock push (A4 as the caller passed it)
  [!b1] bnop    .S2     b3, 5               ; interface 2 off: nothing to send (returns 0, as stock)
||[!b1] mvk     .L1     0, a4
        sub     .L1     a7, a5, a5          ; write - read: -5 .. 5
||      add     .S1     -2, a7, a6          ; the read index that leaves one block queued
||      mv      .L2X    a4, b4              ; L
        cmpgt   .L1     0, a5, a1           ; wrapped
||      cmpgt   .L2X    0, a6, b0
  [a1]  addk    .S1     SLOTS, a5           ; queued packets, 0 .. 5
        cmplt   .L1     2, a5, a1           ; more than one block queued
||[b0]  addk    .S1     SLOTS, a6
  [a1]  stw     .D1T1   a6, *+a3(4)         ; drop the oldest
||      addk    .S1     384, a4             ; R
        mvk     .S2     94, b1              ; 96 frames
        shl     .S1     a7, 10, a9          ; write * 960
        shl     .S1     a7, 6, a16
        sub     .L1     a9, a16, a9
        add     .L1     a3, a9, a8
        addk    .S1     PACKETS - STATE, a8 ; this block's two packets
ploop:  ldw     .D2T2   *b4++, b8
||      ldw     .D1T1   *a4++, a16
        nop     4
        mpysp   .M2     b8, b7, b8
||      mpysp   .M1X    a16, b7, a16
        nop     3
        spint   .L2     b8, b8              ; round, saturate to 32 bits
||      spint   .L1     a16, a16
||      bdec    .S2     ploop, b1
        nop     3
        spack2  .S1X    a16, b8, a17        ; saturate to 16 bits: R in the high half, L in the low
        stw     .D1T1   a17, *a8++[5]       ; channels 1-2 of the frame

        add     .L1     2, a7, a7           ; publish the two packets
        cmpeq   .L1     SLOTS, a7, a1
  [a1]  mvk     .S1     0, a7
  [a1]  addk    .S1     -SLOTS * PACKET, a8 ; the next block's packets
        stw     .D1T1   a7, *a3
        stb     .D1T1   a0, *+a3(12)        ; ready (a0 = ACTIVE = 1)
        zero    .L1     a20
        mvk     .S2     78, b1              ; 80 x 24 bytes = two packets
zloop:  stw     .D1T1   a20, *a8++
||      bdec    .S2     zloop, b1
        stw     .D1T1   a20, *a8++
        stw     .D1T1   a20, *a8++
        stw     .D1T1   a20, *a8++
        stw     .D1T1   a20, *a8++
        stw     .D1T1   a20, *a8++
        bnop    .S2     b3, 5
||      mvk     .L1     0, a4

; ---------------------------------------------------------------------------------------------------------
; mt_tx_next(): replaces both calls of usb_audio_tx_next in usb_audio_tx_event (0xC2549D10, 0xC2549DF0). Sends
; the next 960-byte packet when one is queued, or a zero-length packet, as the stock function does with 192.
mt_tx_next:
        mvkl    .S1     STATE, a3
        mvkh    .S1     STATE, a3
        ldbu    .D1T1   *+a3(ACTIVE_OFF), a0
        ldw     .D1T1   *+a3(4), a5         ; read index
        ldw     .D1T1   *a3, a6             ; write index
        ldbu    .D1T2   *+a3(12), b2        ; ready
        mvkl    .S1     DEVICE, a4          ; (a0 lands after this; the stock function takes no arguments)
  [!a0] bnop    .S1     STOCK_TX, 5         ; stereo: the stock function
        cmpeq   .L1     a5, a6, a1          ; nothing queued
||      mvkh    .S1     DEVICE, a4
  [!b2] mvk     .L1     1, a1               ; or not started: zero-length packet
        shl     .S1     a5, 10, a9          ; read * 960
        shl     .S1     a5, 6, a16
        sub     .L1     a9, a16, a9
  [a1]  zero    .L1     a9                  ; zero-length: the ring's start, as stock
        add     .L1     a3, a9, a9
        b       .S2     SEND                ; tail call: returns to our caller
        addk    .S1     PACKETS - STATE, a9
        mv      .L2X    a9, b4              ; buffer
||      mvk     .S1     PACKET, a6
||      add     .D1     a5, 1, a5
  [a1]  mvk     .S1     0, a6               ; bytes
||      cmpeq   .L1     SLOTS, a5, a2
||      mvk     .S2     1, b6
  [a2]  mvk     .S1     0, a5
  [!a1] stw     .D1T1   a5, *+a3(4)         ; read index + 1

; ---------------------------------------------------------------------------------------------------------
; mt_tap(VoiceTrack *this, block *b): VoiceTrack slot 5 (vtable word 0xC269D794). The drum engine renders each
; track at 32 kHz, 64 frames per 2 ms block; the output stage (0xC24CBE60) brings the mix to 48 kHz with a
; two-tap interpolator over the tables at RS_INDEX and RS_COEF. This runs the stock slot 5, which applies the
; track gain in place and keeps gain * (L + R) of the 64 frames at this + 80, then puts that mono copy through
; the same interpolator, as the stock does for the mix:
;     for i in 0..95:  x = mono[index[i]];  out[i] = c0[i] * last + c1[i] * x;  last = x
; with `last` kept per track from block to block. out / 2 goes, as int16, into this block's packets at
; channel 3 + track index: after the track level, before every effect (they run on the buses).
mt_tap:
        stw     .D2T2   b3, *b15--(8)
        stw     .D2T1   a10, *+b15(4)
        mv      .L1     a4, a10
        callp   .S2     SLOT5, b3
        mvkl    .S1     STATE, a3
        mvkh    .S1     STATE, a3
        ldbu    .D1T1   *+a3(ACTIVE_OFF), a2
        ldw     .D2T2   *+b14(IN_ON), b0    ; interface 2 on (ACTIVE is only latched at the USB start)
        ldw     .D1T1   *+a10(52), a5       ; track index
        ldw     .D1T1   *a3, a7             ; write index
        mvkl    .S1     RS_INDEX, a4
        mvkh    .S1     RS_INDEX, a4
        mvkl    .S2     0x467FFE00, b7      ; 16383.5f: (L + R) / 2 * 32767
        mvkh    .S2     0x467FFE00, b7
        cmpgtu  .L1     8, a5, a1           ; tracks 0-7 only
  [!a1] mvk     .L1     0, a2
  [!b0] mvk     .L1     0, a2
  [!a2] bnop    .S1     tdone, 5
        shl     .S1     a7, 10, a9          ; write * 960
        shl     .S1     a7, 6, a16
        sub     .L1     a9, a16, a9
        add     .L1     a3, a9, a8
        addah   .D1     a8, a5, a8          ; + 2 * index
        addk    .S1     4 - (STATE - PACKETS), a8   ; PACKETS + write * 960 + 2 * index + channels 1-2
        subaw   .D1     a3, 8, a7           ; LAST: one float per track
        addaw   .D1     a7, a5, a7
        ldw     .D1T1   *a7, a9             ; last
        mv      .L2X    a4, b5
        addk    .S2     RS_COEF - RS_INDEX, b5
        addad   .D1     a10, 10, a6         ; this + 80: gain * (L + R), 64 frames
        mvk     .S2     94, b1              ; 96 frames (BDEC runs the body N + 2 times)
tloop:  ldw     .D1T1   *a4++, a16          ; index[i]
||      lddw    .D2T2   *b5++, b17:b16      ; c0[i] (b16), c1[i] (b17)
        nop     4
        ldw     .D1T1   *+a6[a16], a17      ; x
        nop     4
        mpysp   .M1X    a17, b7, a17        ; x, scaled
||      mpysp   .M2X    b16, a9, b18        ; c0 * last
        nop     3
        mpysp   .M2X    b17, a17, b19       ; c1 * x
||      mv      .L1     a17, a9             ; last = x
        nop     3
        addsp   .L2     b18, b19, b18
        nop     3
        spint   .L2     b18, b18            ; round, saturate to 32 bits
||      bdec    .S2     tloop, b1
        nop     3
        spack2  .S2     b18, b18, b18       ; saturate to 16 bits
        sth     .D1T2   b18, *a8++[10]      ; next frame: + 20 bytes
        stw     .D1T1   a9, *a7
tdone:  ldw     .D2T1   *+b15(4), a10
        ldw     .D2T2   *++b15(8), b3
        nop     4
        bnop    .S2     b3, 5
