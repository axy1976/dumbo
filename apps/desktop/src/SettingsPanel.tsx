import { useEffect, useState } from 'react';
import Mascot, { MOODS, type MascotMood } from './Mascot';
import { IS_MAC, acceleratorFromEvent, prettyAccelerator } from './shortcuts';
import type { CoreConfig } from './App';
import { ACCENTS, THEMES, type AccentKey, type Settings, type TextSize, type ThemeKey } from './settings';

interface Props {
  open: boolean;
  onClose: () => void;
  settings: Settings;
  update: <K extends keyof Settings>(key: K, value: Settings[K]) => void;
  reset: () => void;
  config: CoreConfig | null;
  onClear: () => void;
  canClear: boolean;
}

function Toggle({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      className={`switch${checked ? ' switch--on' : ''}`}
      onClick={() => onChange(!checked)}
    >
      <span className="switch__knob" />
    </button>
  );
}

function Segmented<T extends string>({
  value,
  options,
  onChange,
}: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (v: T) => void;
}) {
  return (
    <div className="segmented" role="radiogroup">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={value === o.value}
          className={value === o.value ? 'is-active' : ''}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Click, then press the new combination. Esc cancels. */
function ShortcutInput({ value, onChange, defaultValue }: { value: string; onChange: (v: string) => void; defaultValue: string }) {
  const [capturing, setCapturing] = useState(false);

  useEffect(() => {
    if (!capturing) return;
    const onKey = (e: KeyboardEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (e.key === 'Escape') return setCapturing(false);
      const acc = acceleratorFromEvent(e);
      if (acc) {
        onChange(acc);
        setCapturing(false);
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [capturing, onChange]);

  return (
    <div className="shortcut">
      <button
        type="button"
        className={`kbd${capturing ? ' kbd--capturing' : ''}`}
        onClick={() => setCapturing((c) => !c)}
        onBlur={() => setCapturing(false)}
      >
        {capturing ? 'Press keys…' : prettyAccelerator(value)}
      </button>
      {value !== defaultValue && !capturing && (
        <button type="button" className="linklike" onClick={() => onChange(defaultValue)}>
          Reset
        </button>
      )}
    </div>
  );
}

function Field({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="field">
      <div className="field__label">
        <div className="field__title">{title}</div>
        {hint && <div className="field__hint">{hint}</div>}
      </div>
      <div className="field__control">{children}</div>
    </div>
  );
}

export default function SettingsPanel({ open, onClose, settings, update, reset, config, onClear, canClear }: Props) {
  const [preview, setPreview] = useState<MascotMood>('smile');
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  return (
    <>
      <div className={`scrim${open ? ' scrim--open' : ''}`} onClick={onClose} aria-hidden="true" />
      <aside className={`drawer glass${open ? ' drawer--open' : ''}`} aria-hidden={!open} aria-label="Settings">
        <div className="drawer__head">
          <h2>Settings</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close settings">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        <div className="drawer__body">
          <section>
            <h3>Appearance</h3>
            <div className="themes" role="radiogroup" aria-label="Theme">
              {(Object.keys(THEMES) as ThemeKey[]).map((k) => {
                const t = THEMES[k];
                return (
                  <button
                    key={k}
                    type="button"
                    role="radio"
                    aria-checked={settings.theme === k}
                    className={`theme${settings.theme === k ? ' is-active' : ''}`}
                    onClick={() => update('theme', k)}
                  >
                    <span className="theme__preview" style={{ background: t.preview[0], borderColor: t.preview[2] }}>
                      <span className="theme__bar" style={{ background: t.preview[1], borderColor: t.preview[2] }}>
                        <i style={{ background: t.preview[3] }} />
                        <i style={{ background: t.preview[3], width: '40%' }} />
                      </span>
                      <span className="theme__pill" style={{ background: ACCENTS[settings.accent].color }} />
                    </span>
                    <span className="theme__label">{t.label}</span>
                    <span className="theme__note">{t.note}</span>
                  </button>
                );
              })}
            </div>
            <Field title="Accent">
              <div className="swatches">
                {(Object.keys(ACCENTS) as AccentKey[]).map((k) => (
                  <button
                    key={k}
                    type="button"
                    className={`swatch${settings.accent === k ? ' is-active' : ''}`}
                    style={{ background: ACCENTS[k].color }}
                    onClick={() => update('accent', k)}
                    title={ACCENTS[k].label}
                    aria-label={ACCENTS[k].label}
                  />
                ))}
              </div>
            </Field>
            <Field title="Text size">
              <Segmented<TextSize>
                value={settings.textSize}
                onChange={(v) => update('textSize', v)}
                options={[
                  { value: 'small', label: 'S' },
                  { value: 'medium', label: 'M' },
                  { value: 'large', label: 'L' },
                ]}
              />
            </Field>
            <Field title="Mascot reacts" hint="Eyes follow your cursor; expressions while typing & thinking">
              <Toggle label="Mascot reacts" checked={settings.mascotReacts} onChange={(v) => update('mascotReacts', v)} />
            </Field>
            <Field title="Reduce motion" hint="Turns off all animation">
              <Toggle label="Reduce motion" checked={settings.reduceMotion} onChange={(v) => update('reduceMotion', v)} />
            </Field>
          </section>

          <section>
            <h3>Expressions</h3>
            <div className="expr">
              <div className="expr__stage">
                <Mascot size={140} mood={preview} live={!settings.reduceMotion} />
              </div>
              <div className="expr__grid" role="radiogroup" aria-label="Preview an expression">
                {MOODS.map((m) => (
                  <button
                    key={m.mood}
                    type="button"
                    role="radio"
                    aria-checked={preview === m.mood}
                    className={`expr__btn${preview === m.mood ? ' is-active' : ''}`}
                    onClick={() => setPreview(m.mood)}
                    title={m.label}
                  >
                    <span>{m.emoji}</span>
                  </button>
                ))}
              </div>
            </div>
            <Field title="React to replies" hint="Laughs, blushes or frowns to match what it says">
              <Toggle label="React to replies" checked={settings.reactions} onChange={(v) => update('reactions', v)} />
            </Field>
            <Field title="Idle expressions" hint="Occasional winks and smirks when nothing is happening">
              <Toggle label="Idle expressions" checked={settings.idleExpressions} onChange={(v) => update('idleExpressions', v)} />
            </Field>
          </section>

          <section>
            <h3>Menu bar &amp; shortcuts</h3>
            <Field title={IS_MAC ? 'Show in menu bar' : 'Show in system tray'} hint="Dumbo’s icon next to the clock">
              <Toggle label="Show menu bar icon" checked={settings.showMenuBarIcon} onChange={(v) => update('showMenuBarIcon', v)} />
            </Field>
            <Field title="Keep running when closed" hint="Closing the window hides it; quit from the menu-bar icon">
              <Toggle
                label="Close to menu bar"
                checked={settings.closeToMenuBar && settings.showMenuBarIcon}
                onChange={(v) => update('closeToMenuBar', v)}
              />
            </Field>
            <Field title="Floating mascot" hint="When the window is closed, Dumbo hops onto your screen — drag it, throw it, tap to reopen">
              <Toggle label="Floating mascot" checked={settings.floatingMascot} onChange={(v) => update('floatingMascot', v)} />
            </Field>
            <Field title="Let it wander" hint="Strolls along the bottom of the screen now and then">
              <Toggle label="Let it wander" checked={settings.petWander} onChange={(v) => update('petWander', v)} />
            </Field>
            <Field title="Talk to Dumbo" hint="Global — works in any app">
              <ShortcutInput value={settings.talkShortcut} defaultValue="CommandOrControl+Shift+Space" onChange={(v) => update('talkShortcut', v)} />
            </Field>
            <Field title="Shortcut behaviour">
              <Segmented<'hold' | 'toggle'>
                value={settings.talkMode}
                onChange={(v) => update('talkMode', v)}
                options={[
                  { value: 'hold', label: 'Hold to talk' },
                  { value: 'toggle', label: 'Press to start / stop' },
                ]}
              />
            </Field>
            <Field title="Show / hide window" hint="Global">
              <ShortcutInput value={settings.toggleShortcut} defaultValue="CommandOrControl+Shift+D" onChange={(v) => update('toggleShortcut', v)} />
            </Field>
          </section>

          <section>
            <h3>Voice</h3>
            <Field title="Speak replies to voice" hint="Dumbo answers out loud after you talk">
              <Toggle label="Speak replies to voice" checked={settings.voiceReplies} onChange={(v) => update('voiceReplies', v)} />
            </Field>
            <Field title="Speak typed replies too">
              <Toggle label="Speak typed replies" checked={settings.speakReplies} onChange={(v) => update('speakReplies', v)} />
            </Field>
            <Field title="Conversation mode" hint="Keeps listening after each reply, like a real call. Esc ends it">
              <Toggle label="Conversation mode" checked={settings.handsFree} onChange={(v) => update('handsFree', v)} />
            </Field>
            <p className="muted small">
              Everything runs on this Mac. The first time you talk, Whisper may download its speech model (~145&nbsp;MB) unless
              <code> DUMBO_STT_MODEL</code> points to a local folder.
            </p>
          </section>

          <section>
            <h3>Chat</h3>
            <Field title="Typing effect" hint="Reveal replies as if Dumbo is typing">
              <Toggle label="Typing effect" checked={settings.typingEffect} onChange={(v) => update('typingEffect', v)} />
            </Field>
            <Field title="Typing speed" hint={`${settings.typingSpeed} characters / second`}>
              <input
                type="range"
                min={20}
                max={240}
                step={10}
                value={settings.typingSpeed}
                disabled={!settings.typingEffect}
                style={{ '--pct': `${((settings.typingSpeed - 20) / 220) * 100}%` } as React.CSSProperties}
                onChange={(e) => update('typingSpeed', Number(e.target.value))}
              />
            </Field>
            <Field title="Enter to send" hint="Off: use ⌘/Ctrl+Enter instead">
              <Toggle label="Enter to send" checked={settings.enterToSend} onChange={(v) => update('enterToSend', v)} />
            </Field>
            <Field title="Show mood & memories" hint="Small details under each reply">
              <Toggle label="Show details" checked={settings.showDetails} onChange={(v) => update('showDetails', v)} />
            </Field>
          </section>

          <section>
            <h3>Dumbo core</h3>
            {config ? (
              <dl className="about">
                <dt>Language model</dt>
                <dd>{config.provider}</dd>
                <dt>Model file</dt>
                <dd title={config.model_path ?? ''}>{config.model_path ? config.model_path.split('/').pop() : '—'}</dd>
                <dt>Speech → text</dt>
                <dd>{config.stt_provider}</dd>
                <dt>Text → speech</dt>
                <dd>
                  {config.tts_provider} ({config.kokoro_voice})
                </dd>
                <dt>Emotions</dt>
                <dd>{config.emotions ? 'On' : 'Off'}</dd>
                <dt>Memory</dt>
                <dd title={config.memory_db}>{config.memory_db}</dd>
              </dl>
            ) : (
              <p className="muted">Core not connected yet.</p>
            )}
          </section>

          <section className="actions">
            <button className="btn" onClick={onClear} disabled={!canClear}>
              Clear conversation
            </button>
            <button className="btn btn--ghost" onClick={reset}>
              Reset settings
            </button>
          </section>
        </div>
      </aside>
    </>
  );
}
