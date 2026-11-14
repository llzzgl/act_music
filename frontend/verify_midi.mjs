import { readFileSync } from "node:fs";
import midiPkg from "@tonejs/midi";

const { Midi } = midiPkg;
const path = process.argv[2];
const buffer = readFileSync(path);
const midi = new Midi(buffer.buffer.slice(buffer.byteOffset, buffer.byteOffset + buffer.byteLength));

const ppq = midi.header.ppq;
const tempos = midi.header.tempos.map((tempo) => ({ bpm: tempo.bpm, ticks: tempo.ticks }));
const notes = midi.tracks.flatMap((track) =>
  track.notes.map((note) => ({ midi: note.midi, ticks: note.ticks, dur: note.durationTicks })),
);
const firstBeat = Math.min(...notes.map((note) => note.ticks));
const lastBeat = Math.max(...notes.map((note) => note.ticks + note.dur));
console.log("ppq        :", ppq);
console.log("tempos     :", JSON.stringify(tempos));
console.log("tracks     :", midi.tracks.length, "notes:", notes.length);
console.log("beat range :", (firstBeat / ppq).toFixed(2), "->", (lastBeat / ppq).toFixed(2));
console.log("first note :", notes[0].midi, "at beat", (notes[0].ticks / ppq).toFixed(2));
