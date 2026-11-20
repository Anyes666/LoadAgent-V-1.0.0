/** Absolute simulation seconds. Frame frequency never enters the replay model. */
export class PlaybackClock {
  private at = 0;
  private anchor = 0;
  private rate = 1;
  private end = Infinity;
  private playing = false;
  private hidden = false;

  sample(now = performance.now()) {
    const elapsed = this.playing && !this.hidden ? Math.max(0, now - this.anchor) / 1000 : 0;
    return Math.min(this.end, this.at + elapsed * this.rate);
  }

  seek(at: number, now = performance.now()) {
    this.at = at;
    this.anchor = now;
  }

  configure(playing: boolean, rate: number, end: number, now = performance.now()) {
    this.seek(this.sample(now), now);
    this.playing = playing;
    this.rate = rate;
    this.end = end;
  }

  visibility(hidden: boolean, now = performance.now()) {
    this.seek(this.sample(now), now);
    this.hidden = hidden;
  }
}

