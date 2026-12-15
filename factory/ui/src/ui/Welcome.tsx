import moodWave from "../mascot/wave.png";
import waveVideo from "../mascot/wave.mp4";

/** An empty board or inbox: the mascot waves (a still picture when the person asked for less motion). */
export function Welcome({ testId = "welcome", children }: { testId?: string; children: React.ReactNode }) {
  const still = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  return (
    <div className="welcome" data-testid={testId}>
      {still ? <img src={moodWave} alt="The factory mascot waves hello" />
        : <video src={waveVideo} poster={moodWave} autoPlay loop muted playsInline aria-label="The factory mascot waves hello" />}
      <p>{children}</p>
    </div>
  );
}
