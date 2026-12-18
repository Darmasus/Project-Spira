"""FFX (SLUS_203.12) voice clips: the sound driver plays a voice line by its disc sector (EE->IOPSOUND
command 0x34, word 1 = LSN). Each clip is a run of sectors, each a 0x20-byte "VS" header (+0x08 sector
index, +0x0c sectors left incl. this one, +0x10 pitch (0x1000 = 48 kHz), +0x14 unknown) and 0x7e0
bytes of mono PS-ADPCM (126 frames, the last flagged loop end; the first sector's first frame is 0).
Clips are packed back to back in the voice files of folders 0x19 and 0x1b.

The game names a line by a voice id (FUN_002d4738): id >> 12 is the decimal number ccssii and the
low 12 bits two letters ((id >> 6 & 31) + 0x60, (id & 31) + 0x60): the file name "ve<ccssii><xy>.vs",
xy = the speaker (td Tidus, yn Yuna, an Auron, km Kimahri, wk Wakka, rr Lulu, rk Rikku, sm Seymour;
ga-gd crowds; each matches the subtitle speaker of its scenes). The voice table (folder 0x19 file 0,
read by FUN_002d4298) has per cc, ss, ii the sector of the clip in file cc + 1 of folder 0x19
(cc <= 20) or file cc of folder 0x1b. Event scripts keep the ids of their lines in their constant
tables (aligned runs of ids in the event files of folder 0xc).

  list <eeram> <iso> <out.tsv>              every clip: lsn, sectors, pitch, folder, file, voice, speaker
  wav  <iso> <out dir> <list.tsv> [lsn..]    decode clips (all, or the given LSNs) to <lsn>.wav
  cues <iso> <list.tsv> <rhubarb.exe> <cue dir> [jobs]
                                             mouth shapes (Rhubarb Lip Sync, <lsn>.tsv) of the party's
                                             lines and the lines of no known speaker (battle)
  env  <iso> <list.tsv> <cue dir> <env dir>  loudness of every clip with cues, per 10 ms (<lsn>.env:
                                             one byte each, 200 = the clip's loud parts (its 95th
                                             percentile), 0 = 30 dB below; 30 ms smoothed)
  pack <list.tsv> <cue dir> <out.bin> [env dir]
                                             the cues of every clip in one file for the game
                                             (PS2X_FFX_LIPSYNC): "FLS1", count, per clip lsn, voice,
                                             speaker (2 chars), cue count (u16), first cue (u32);
                                             then cues: time in 10 ms (u16), shape letter, 0.
                                             With an env dir "FLS2": per clip also loudness count
                                             and first (u32 each); the loudness bytes after the cues"""
import collections, os, struct, subprocess, sys, tempfile, wave
from concurrent.futures import ThreadPoolExecutor

VOICE_FOLDERS = (0x19, 0x1b)
EVENT_FOLDER = 0xc
FILTERS = ((0, 0), (60, 0), (115, -52), (98, -55), (122, -60))
PARTY = ('td', 'yn', 'an', 'km', 'wk', 'rr', 'rk', 'sm')


def clips_in(iso, first, sectors):
    lsn, end = first, first + sectors
    while lsn < end:
        iso.seek(lsn * 0x800)
        h = iso.read(0x30)
        if h[:2] != b'VS':
            lsn += 1
            continue
        size, pitch, f14 = struct.unpack_from('<III', h, 0x0c)
        if size == 0:
            lsn += 1
            continue
        yield lsn, size, pitch, f14
        lsn += size


def decode(iso, lsn, size):
    iso.seek(lsn * 0x800)
    raw = iso.read(size * 0x800)
    data = b''.join(raw[o + 0x20:o + 0x800] for o in range(0, len(raw), 0x800))
    out, s1, s2 = [], 0, 0
    for o in range(0, len(data) - 15, 16):
        sf, flags = data[o], data[o + 1]
        shift, f = sf & 15, min(sf >> 4, 4)
        k0, k1 = FILTERS[f]
        for b in data[o + 2:o + 16]:
            for nib in (b & 15, b >> 4):
                v = (nib << 12) & 0xFFFF
                v = v - 0x10000 if v & 0x8000 else v
                v = (v >> shift) + ((s1 * k0 + s2 * k1 + 32) >> 6)
                v = max(-32768, min(32767, v))
                s2, s1 = s1, v
                out.append(v)
    return out


def write_wav(iso, row, path):
    pcm = decode(iso, int(row['lsn']), int(row['sectors']))
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(round(48000 * int(row['pitch'], 16) / 0x1000))
        w.writeframes(struct.pack('<%dh' % len(pcm), *pcm))


def loudness(pcm, rate):
    """Per 10 ms: RMS over 20 ms, in dB against the clip's loud parts, as bytes (200 = loud)."""
    import math
    hop, win = max(1, round(rate / 100)), max(1, round(rate / 50))
    sq = [0]
    for v in pcm:
        sq.append(sq[-1] + v * v)
    rms = []
    for start in range(0, len(pcm), hop):
        lo, hi = max(0, start - win // 2), min(len(pcm), start + win // 2)
        rms.append(math.sqrt((sq[hi] - sq[lo]) / max(1, hi - lo)))
    voiced = sorted(r for r in rms if r > 30.0)
    ref = voiced[int(len(voiced) * 0.95)] if voiced else 1.0
    level = [min(1.25, max(0.0, 1.0 + 20.0 * math.log10(max(r, 1e-3) / ref) / 30.0)) for r in rms]
    smooth = [sum(level[max(0, i - 1):i + 2]) / len(level[max(0, i - 1):i + 2]) for i in range(len(level))]
    return bytes(round(v * 200) for v in smooth)


def voice_table(ft):
    """{voice number: (folder, file index, sector in file)} from the game's voice table."""
    t = ft.read(ft.folder_start(0x19))
    u16 = lambda o: struct.unpack_from('<H', t, o)[0]
    out = {}
    for c in range(u16(0)):
        co = u16(2 + 2 * c)
        for s in range(u16(co)):
            so = u16(co + 2 + 2 * s)
            for i in range(u16(so)):
                sector = u16(so + 2 + 2 * i)
                if sector != 0xffff:
                    out[c * 10000 + s * 100 + i] = (0x1b, c, sector) if c > 20 else (0x19, c + 1, sector)
    return out


def voice_id(word, voices):
    """(voice number, speaker letters) if the word is a voice id of a clip, else None."""
    a, b, n = (word >> 6) & 31, word & 31, word >> 12
    if word & 0x820 or not (1 <= a <= 26 and 1 <= b <= 26) or n == 0 or n not in voices:
        return None
    return n, chr(0x60 + a) + chr(0x60 + b)


def speakers(ft, voices):
    """{voice number: speaker} from the constant tables of the event scripts: ids next to another
    id (the tables keep a scene's lines together; lone matches elsewhere are mostly chance), and
    lone ones of a speaker already seen in tables."""
    from ffx_files import is_compressed, decompress
    starts = sorted(s for f in range(0x1e3) for s in [ft.folder_start(f)] if s is not None)
    first = ft.folder_start(EVENT_FOLDER)
    votes, lone = collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter)
    for k in range(first, min(x for x in starts if x > first)):
        d = ft.read(k)
        if not d:
            continue
        if is_compressed(d):
            try:
                d = decompress(d)
            except ValueError:
                continue
        if d[:4] != b'EV01':
            continue
        ids = [voice_id(w, voices) for w in struct.unpack_from('<%dI' % ((len(d) - 0x40) // 4), d, 0x40)]
        for i, r in enumerate(ids):
            if r:
                paired = (i > 0 and ids[i - 1]) or (i + 1 < len(ids) and ids[i + 1])
                (votes if paired else lone)[r[0]][r[1]] += 1
    seen = collections.Counter(c.most_common(1)[0][0] for c in votes.values())
    out = {n: c.most_common(1)[0][0] for n, c in votes.items()}
    for n, c in lone.items():
        if n not in out:
            known = [(k, m) for k, m in c.items() if seen[k] >= 30]
            if known:
                out[n] = max(known, key=lambda x: x[1])[0]
    return out


def read_list(path):
    lines = open(path).read().splitlines()
    head = lines[0].split('\t')
    return [dict(zip(head, l.split('\t'))) for l in lines[1:]]


def main():
    cmd = sys.argv[1]
    if cmd == 'list':
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from ffx_files import FileTable
        ft = FileTable(open(sys.argv[2], 'rb').read(), sys.argv[3])
        voices = voice_table(ft)
        by_lsn = {(ft.entry(ft.folder_start(folder) + index) & 0x3FFFFF) + sector: (n, folder, index)
                  for n, (folder, index, sector) in voices.items()}
        who = speakers(ft, voices)
        rows = []
        for folder in VOICE_FOLDERS:
            s = ft.folder_start(folder)
            e = min(x for f in range(0x1e3) for x in [ft.folder_start(f)] if x is not None and x > s)
            for k in range(s, e):
                size = ft.size(k)
                if not size:
                    continue
                for lsn, sec, pitch, f14 in clips_in(ft.iso, ft.entry(k) & 0x3FFFFF, (size + 0x7FF) // 0x800):
                    n = by_lsn.get(lsn, (None,))[0]
                    rows.append((lsn, sec, pitch, folder, k - s, '%06d' % n if n is not None else '-',
                                 who.get(n, '-')))
        with open(sys.argv[4], 'w', newline='\n') as out:
            out.write('lsn\tsectors\tpitch\tfolder\tfile\tvoice\tspeaker\n')
            for r in sorted(rows):
                out.write('%d\t%d\t%x\t%x\t%x\t%s\t%s\n' % r)
        count = collections.Counter(r[6] for r in rows)
        print(len(rows), 'clips,', sum(r[5] != '-' for r in rows), 'in the voice table;',
              ', '.join('%s %d' % (p, count[p]) for p in PARTY), '; other', len(rows) - sum(count[p] for p in PARTY) - count['-'],
              '; unknown', count['-'])
    elif cmd == 'wav':
        iso = open(sys.argv[2], 'rb')
        os.makedirs(sys.argv[3], exist_ok=True)
        want = set(int(x) for x in sys.argv[5:])
        for r in read_list(sys.argv[4]):
            if not want or int(r['lsn']) in want:
                write_wav(iso, r, os.path.join(sys.argv[3], '%s.wav' % r['lsn']))
    elif cmd == 'cues':
        iso_path, rows, rhubarb, cue_dir = sys.argv[2], read_list(sys.argv[3]), os.path.abspath(sys.argv[4]), sys.argv[5]
        jobs = int(sys.argv[6]) if len(sys.argv) > 6 else max(1, os.cpu_count() // 3)
        os.makedirs(cue_dir, exist_ok=True)
        todo = [r for r in rows if r['speaker'] in PARTY + ('-',)
                and not os.path.exists(os.path.join(cue_dir, r['lsn'] + '.tsv'))]
        print(len(todo), 'clips to do', flush=True)
        below_normal = 0x4000 if os.name == 'nt' else 0

        def one(r):
            iso = open(iso_path, 'rb')
            fd, wav = tempfile.mkstemp(suffix='.wav', dir=cue_dir)
            os.close(fd)
            try:
                write_wav(iso, r, wav)
                tmp = os.path.join(cue_dir, r['lsn'] + '.part')
                subprocess.run([rhubarb, '-q', '--threads', '1', '-f', 'tsv', '--extendedShapes', 'GHX', '-o', tmp, wav],
                               check=True, creationflags=below_normal, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                os.replace(tmp, os.path.join(cue_dir, r['lsn'] + '.tsv'))
            finally:
                os.remove(wav)
                iso.close()

        done = 0
        with ThreadPoolExecutor(jobs) as pool:
            for _ in pool.map(one, todo):
                done += 1
                if done % 100 == 0:
                    print(done, 'done', flush=True)
        print('all done', flush=True)
    elif cmd == 'env':
        iso = open(sys.argv[2], 'rb')
        rows, cue_dir, env_dir = read_list(sys.argv[3]), sys.argv[4], sys.argv[5]
        os.makedirs(env_dir, exist_ok=True)
        done = 0
        for r in rows:
            out = os.path.join(env_dir, r['lsn'] + '.env')
            if os.path.exists(out) or not os.path.exists(os.path.join(cue_dir, r['lsn'] + '.tsv')):
                continue
            pcm = decode(iso, int(r['lsn']), int(r['sectors']))
            with open(out + '.part', 'wb') as f:
                f.write(loudness(pcm, 48000 * int(r['pitch'], 16) / 0x1000))
            os.replace(out + '.part', out)
            done += 1
            if done % 500 == 0:
                print(done, 'done', flush=True)
        print('all done:', done, flush=True)
    elif cmd == 'pack':
        rows, cue_dir = read_list(sys.argv[2]), sys.argv[3]
        env_dir = sys.argv[5] if len(sys.argv) > 5 else None
        entries, cues, envs = [], [], []
        env_total = 0
        for r in rows:
            path = os.path.join(cue_dir, r['lsn'] + '.tsv')
            if not os.path.exists(path):
                continue
            mine = []
            for line in open(path).read().splitlines():
                t, shape = line.split('\t')
                mine.append((round(float(t) * 100), shape.strip()[:1]))
            voice = int(r['voice']) if r['voice'] != '-' else 0xFFFFFFFF
            speaker = r['speaker'].encode() if r['speaker'] != '-' else b'\0\0'
            entry = struct.pack('<II2sHI', int(r['lsn']), voice, speaker, len(mine), len(cues))
            if env_dir is not None:
                env_path = os.path.join(env_dir, r['lsn'] + '.env')
                env = open(env_path, 'rb').read() if os.path.exists(env_path) else b''
                entry += struct.pack('<II', len(env), env_total)
                envs.append(env)
                env_total += len(env)
            entries.append(entry)
            cues += mine
        with open(sys.argv[4], 'wb') as out:
            out.write((b'FLS2' if env_dir is not None else b'FLS1') + struct.pack('<I', len(entries)))
            out.write(b''.join(entries))
            out.write(b''.join(struct.pack('<HBB', min(t, 0xFFFF), ord(s), 0) for t, s in cues))
            out.write(b''.join(envs))
        print(len(entries), 'clips,', len(cues), 'cues,', env_total, 'loudness frames')


if __name__ == '__main__':
    main()
