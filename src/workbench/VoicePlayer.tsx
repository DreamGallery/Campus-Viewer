import { useCallback, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Loader2, Volume1, Pause } from 'lucide-react';
import Select from '../Select';
import type { VoiceClip } from '../catalog';
import { voiceSource } from './voice-bank';

type Props = {
  clips: VoiceClip[];
  row: number;
  speaker: ReactNode;
  active: boolean;
  select: (row: number | null) => void;
};

async function decode(bytes: Uint8Array) {
  const { decodeHca } = await import('./hca');
  return decodeHca(bytes);
}

export function VoicePlayer({ clips, row, speaker, active, select }: Props) {
  const [selected, setSelected] = useState(0);
  const [status, setStatus] = useState<'idle' | 'loading' | 'playing' | 'failed'>('idle');
  const [time, setTime] = useState(0), [duration, setDuration] = useState(0);
  const player = useRef<HTMLAudioElement>(null);
  const requested = useRef(false);
  const controller = useRef<AbortController | null>(null);
  const clip = clips[selected] || clips[0];

  const play = useCallback(async (audio: HTMLAudioElement, signal: AbortSignal) => {
    try {
      if (!audio.src) {
        const source = voiceSource(clip, signal, decode);
        if (typeof source === 'string') audio.src = source;
        else {
          const blob = await source;
          if (signal.aborted) return;
          audio.src = URL.createObjectURL(blob);
        }
      }
      if (audio.error) audio.load();
      await audio.play();
    } catch (error) {
      if (!signal.aborted && !(error instanceof DOMException && error.name === 'AbortError')) setStatus('failed');
    }
  }, [clip]);

  // Only the selected row owns a media element. Filtering a row back into view
  // must never restart a previous request without an explicit click.
  useLayoutEffect(() => {
    const audio = player.current;
    if (!audio) return;
    const request = new AbortController();
    controller.current = request;
    if (requested.current) {
      requested.current = false;
      void play(audio, request.signal);
    }
    return () => {
      request.abort();
      controller.current = null;
      audio.pause();
      if (audio.src.startsWith('blob:')) URL.revokeObjectURL(audio.src);
      audio.removeAttribute('src');
      audio.load();
    };
  }, [active, play]);

  const loading = active && status === 'loading';
  const playing = active && status === 'playing';
  function toggle() {
    const audio = player.current;
    if (loading) {
      select(null);
      setStatus('idle');
    } else if (audio && !audio.paused) {
      audio.pause();
    } else {
      setStatus('loading');
      if (audio && controller.current) void play(audio, controller.current.signal);
      else {
        requested.current = true;
        select(row);
      }
    }
  }

  const action = loading ? '取消加载' : playing ? '暂停' : '播放';
  const Icon = loading ? Loader2 : playing ? Pause : Volume1;
  return <div className="work-voice">
    <div className="work-voice-header">
      <div className="work-voice-speaker">
        {speaker}
        <button className="work-voice-toggle" type="button" title={action + '语音'} aria-label={`${action}第 ${row} 条语音`} onClick={toggle}>
          <Icon className={loading ? 'animate-spin motion-reduce:animate-none' : undefined} size={18} strokeWidth={1.75} aria-hidden="true" />
        </button>
      </div>
      {clips.length > 1 && <Select aria-label={`第 ${row} 条台词语音版本`} value={selected} onChange={e => {
        if (active) select(null);
        setSelected(Number(e.target.value));
        setStatus('idle');
        setTime(0);
        setDuration(0);
      }}>{clips.map((_, i) => <option key={i} value={i}>语音 {i + 1}</option>)}</Select>}
    </div>
    {active && <audio ref={player} preload="none"
      onPlaying={() => setStatus('playing')}
      onPause={() => setStatus('idle')}
      onEnded={() => setStatus('idle')}
      onTimeUpdate={e => setTime(e.currentTarget.currentTime)}
      onLoadedMetadata={e => {
        const audio = e.currentTarget;
        setDuration(audio.duration);
        if (time > 0 && time < audio.duration) audio.currentTime = time;
      }}
      onError={() => setStatus('failed')}
    />}
    {duration > 0 && <div className="work-voice-progress">
      <input type="range" aria-label={`第 ${row} 条语音进度`} min={0} max={duration} step={0.05} value={time} onChange={e => {
        const value = Number(e.target.value);
        setTime(value);
        if (player.current?.readyState) player.current.currentTime = value;
      }} />
      <span className="work-voice-time">{time.toFixed(1)} / {duration.toFixed(1)} 秒</span>
    </div>}
    {status === 'failed' && <small role="status">语音暂时无法播放，请点击重试。</small>}
  </div>;
}
