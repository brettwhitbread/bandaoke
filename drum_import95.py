"""Add percussion notation to the existing Guitar Pro import."""
import io
import sys
import zipfile
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree as ET


DRUMS = {
    35: 'Kick', 36: 'Kick', 37: 'Rim', 38: 'Snare', 39: 'Clap', 40: 'Snare',
    41: 'Floor tom', 42: 'Closed hat', 43: 'Floor tom', 44: 'Pedal hat',
    45: 'Low tom', 46: 'Open hat', 47: 'Mid tom', 48: 'High tom',
    49: 'Crash', 50: 'High tom', 51: 'Ride', 52: 'China', 53: 'Ride bell',
    55: 'Splash', 57: 'Crash', 59: 'Ride',
}


def drum_pitch(midi):
    return DRUMS.get(midi, f'Drum {midi}')



def gpx_score(raw):
    limit = 64 * 1024 * 1024
    if raw.startswith(b'BCFZ'):
        expected = int.from_bytes(raw[4:8], 'little')
        if not 4 <= expected <= limit:
            raise ValueError('Invalid GPX uncompressed length')
        bit = 64
        def take(count, reverse=False):
            nonlocal bit
            if bit + count > len(raw)*8:
                raise ValueError('Incomplete GPX compressed data')
            value = 0
            for i in range(count):
                digit = (raw[bit//8] >> (7-bit%8)) & 1
                value |= digit << (i if reverse else count-1-i)
                bit += 1
            return value
        out = bytearray()
        while len(out) < expected and bit+3 <= len(raw)*8:
            if take(1):
                width = take(4)
                offset = take(width, True)
                size = min(offset, take(width, True))
                if offset > len(out):
                    raise ValueError('Invalid GPX compression offset')
                start = len(out)-offset
                out.extend(out[start:start+size])
            else:
                out.extend(take(8) for _ in range(take(2, True)))
        raw = out
    if raw[:4] != b'BCFS':
        raise ValueError('Invalid GPX filesystem')
    disk = memoryview(raw)[4:]
    def integer(at):
        return int.from_bytes(disk[at:at+4], 'little')
    for base in range(4096,len(disk)-151,4096):
        if integer(base)!=2 or bytes(disk[base+4:base+131]).split(b'\0')[0].lower()!=b'score.gpif':
            continue
        size = integer(base+140)
        if not 0<size<=20*1024*1024:
            raise ValueError('Invalid GPX score size')
        score=bytearray()
        for pos in range(base+148,min(base+4096,len(disk)-3),4):
            sector=integer(pos)
            if not sector:break
            start=sector*4096
            count=min(4096,size-len(score))
            if start+count>len(disk):raise ValueError('Missing GPX sector')
            score.extend(disk[start:start+count])
            if len(score)==size:break
        if len(score)!=size:raise ValueError('Incomplete GPX score')
        root=ET.fromstring(score)
        for track in root.findall('./Tracks/Track'):
            tuning=track.find("./Properties/Property[@name='Tuning']")
            if tuning is not None and track.find('Staves/Staff') is None:
                staff=ET.SubElement(ET.SubElement(track,'Staves'),'Staff')
                ET.SubElement(staff,'Properties').append(tuning)
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('Content/score.gpif',ET.tostring(root,encoding='utf-8'))
        return buf.getvalue()
    raise ValueError('GPX score.gpif not found')

def parse_gp95(raw, original):
    if raw[:4] in (b'BCFS', b'BCFZ'):
        raw = gpx_score(raw)
    if raw.startswith(b'PK'):
        result = original(raw)
        with zipfile.ZipFile(io.BytesIO(raw)) as score:
            node = score.getinfo('Content/score.gpif')
            if node.file_size > 20 * 1024 * 1024:
                raise ValueError('GP score too large')
            root = ET.fromstring(score.read(node))
        drums = {track['id']: track for track in gpif_drums(root)}
        existing = {str(track['id']) for track in result['tracks'] if track.get('percussion') and track.get('notes')}
        drums = {key: track for key, track in drums.items() if key not in existing}
        result['tracks'] = [track for track in result['tracks'] if str(track['id']) not in drums]
        result['tracks'].extend(drums.values())
        return result
    for filename in ('v95_guitarpro.whl', 'v95_attrs.whl'):
        package = str(Path(__file__).with_name(filename))
        if package not in sys.path:
            sys.path.append(package)
    import guitarpro
    try:
        score = guitarpro.parse(io.BytesIO(raw))
    except Exception as error:
        raise ValueError(f'Could not read Guitar Pro file: {error}') from error
    tracks = []
    for index, track in enumerate(score.tracks):
        percussion = track.isPercussionTrack
        tuning = {string.number: string.value for string in track.strings}
        notes = []
        for measure in track.measures:
            for voice in measure.voices:
                for beat in voice.beats:
                    for note in beat.notes:
                        if not percussion and note.string not in tuning:
                            continue
                        pitch = note.value if percussion else tuning[note.string] + note.value
                        label = drum_pitch(pitch) if percussion else note_name(pitch)
                        notes.append({
                            'id': str(len(notes)), 'start_beats': (beat.start - 960) / 960,
                            'duration_beats': beat.duration.time / 960,
                            'midi': pitch, 'fret': None if percussion else note.value, 'note': label,
                            'string_name': label if percussion else note_name(tuning[note.string]),
                            'source_bar': measure.number,
                            'meter': f'{measure.timeSignature.numerator}/{measure.timeSignature.denominator.value}',
                            'tie_destination': note.type.name == 'tie',
                            'slide_flags': int(bool(note.effect.slides)),
                        })
        if notes:
            lanes = list(dict.fromkeys(note['string_name'] for note in notes))
            tracks.append({'id': str(index), 'name': track.name, 'percussion': percussion,
                           'strings': lanes if percussion else [note_name(string.value) for string in track.strings],
                           'notes': notes})
    return {'tracks': tracks}


def note_name(pitch):
    return ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')[pitch % 12] + str(pitch // 12 - 1)


def gpif_drums(root):
    from bandaoke_gp_import import _duration, _playback_order

    tables = {tag: {item.get('id'): item for item in root.findall(tag + '/*')}
              for tag in ('Bars', 'Voices', 'Beats', 'Notes', 'Rhythms')}
    master = root.findall('MasterBars/*')
    playback = _playback_order(master)
    for index, track in enumerate(root.findall('Tracks/*')):
        instrument = track.findtext('InstrumentSet/Name', '')
        name = track.findtext('Name', 'Drums')
        if not any(word in (instrument + ' ' + name).lower() for word in ('drum', 'percussion')):
            continue
        articulations = track.findall('InstrumentSet/Elements/Element/Articulations/Articulation')
        pos = Fraction(0)
        notes = []
        for performed_bar, source_index in enumerate(playback, 1):
            bar_index = source_index + 1
            bar = master[source_index]
            meter = bar.findtext('Time', '4/4')
            numerator, denominator = map(int, meter.split('/'))
            bars = bar.findtext('Bars', '').split()
            part = tables['Bars'].get(bars[index]) if index < len(bars) else None
            for voice_id in part.findtext('Voices', '').split() if part is not None else ():
                voice = tables['Voices'].get(voice_id)
                beat_pos = pos
                for beat_id in voice.findtext('Beats', '').split() if voice is not None else ():
                    beat = tables['Beats'].get(beat_id)
                    if beat is None:
                        continue
                    rhythm = beat.find('Rhythm')
                    duration = _duration(tables['Rhythms'].get(rhythm.get('ref'))) if rhythm is not None else Fraction(1)
                    for note_id in beat.findtext('Notes', '').split():
                        note = tables['Notes'].get(note_id)
                        if note is None:
                            continue
                        ordinal = note.findtext('InstrumentArticulation', '')
                        if not ordinal.isdecimal():
                            continue
                        ordinal = int(ordinal)
                        articulation = articulations[ordinal] if ordinal < len(articulations) else None
                        label = 'Drum ' + str(ordinal + 1)
                        midi = None
                        if articulation is not None:
                            pitch = articulation.findtext('OutputMidiNumber', '')
                            if pitch.isdecimal():
                                midi = int(pitch)
                                label = drum_pitch(midi)
                            label = articulation.findtext('Name') or label
                        notes.append({'id': str(len(notes)), 'start_beats': float(beat_pos), 'duration_beats': float(duration),
                                      'midi': midi, 'fret': None, 'note': label, 'string_name': label,
                                      'source_bar': bar_index, 'performance_bar': performed_bar, 'meter': meter})
                    beat_pos += duration
            pos += Fraction(numerator * 4, denominator)
        if notes:
            yield {'id': track.get('id', str(index)), 'name': name, 'percussion': True,
                   'strings': list(dict.fromkeys(note['string_name'] for note in notes)), 'notes': notes}
