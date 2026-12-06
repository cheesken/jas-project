import React, { useState } from 'react';
import { api, pickFolder } from '../api';
import { uploadFile, importChromeHistory, importSafariHistory, safariAvailable } from '../ingest';
import { COLORS, buttons } from '../ui';

const STEPS = ['welcome', 'data', 'done'];

const styles = {
  page: {
    height: '100%',
    overflowY: 'auto',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    padding: '48px 16px',
    boxSizing: 'border-box',
  },
  panel: { width: '100%', maxWidth: '520px', display: 'flex', flexDirection: 'column', gap: '18px' },
  step: { fontSize: '12px', letterSpacing: '0.06em', textTransform: 'uppercase', color: COLORS.muted, fontWeight: 600 },
  title: { fontSize: '28px', fontWeight: 600, margin: 0, color: COLORS.text, textWrap: 'balance' },
  text: { fontSize: '15px', color: COLORS.muted, margin: 0, lineHeight: 1.55 },
  actions: { display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' },
  dataButtons: { display: 'flex', flexDirection: 'column', gap: '8px', alignItems: 'flex-start' },
  folder: { fontSize: '13px', color: COLORS.text, overflowWrap: 'anywhere' },
};

export default function OnboardingScreen({ onFinish, showToast }) {
  const [phase, setPhase] = useState('welcome');
  const [folders, setFolders] = useState([]);

  const addFolder = async () => {
    const path = await pickFolder();
    if (!path) return;
    try {
      const { path: saved } = await api('/settings/watch', { method: 'POST', body: JSON.stringify({ path }) });
      setFolders((prev) => (prev.includes(saved) ? prev : [...prev, saved]));
      showToast(`Watching ${saved.split('/').pop()}. Files already in it are being added.`, 'success');
    } catch (err) {
      showToast(`Could not watch that folder: ${err.message}`, 'error');
    }
  };

  const skip = <button style={buttons.link} onClick={onFinish} data-testid="onboarding-skip">Skip setup</button>;
  const stepIndex = STEPS.indexOf(phase);

  return (
    <div style={styles.page} data-testid="onboarding">
      <div style={styles.panel}>
        {stepIndex >= 0 && <span style={styles.step}>Step {stepIndex + 1} of {STEPS.length}</span>}

        {phase === 'welcome' && (
          <>
            <h1 style={styles.title}>Your memory, on your Mac.</h1>
            <p style={styles.text}>
              Search your documents, screenshots and browsing history by asking questions in plain language.
              Everything is indexed and answered on this computer. Nothing is sent to the internet.
            </p>
            <div style={styles.actions}>
              <button style={buttons.primary} onClick={() => setPhase('data')}>Get started</button>
              {skip}
            </div>
          </>
        )}

        {phase === 'data' && (
          <>
            <h1 style={styles.title}>Add your files</h1>
            <p style={styles.text}>
              Pick a folder to add everything in it now and anything you save there later, or add files one at a time.
              You can change this later in Settings.
            </p>
            <div style={styles.dataButtons}>
              <button style={buttons.primary} onClick={addFolder}>Choose a folder</button>
              {folders.map((f) => <span key={f} style={styles.folder} data-testid="onboarding-folder">Adding files from {f}</span>)}
              <button style={buttons.secondary} onClick={() => uploadFile(showToast)}>Add a file</button>
              <button style={buttons.secondary} onClick={() => importChromeHistory(showToast)}>Add Chrome history</button>
              {safariAvailable() && (
                <button style={buttons.secondary} onClick={() => importSafariHistory(showToast)}>Add Safari history</button>
              )}
            </div>
            <div style={styles.actions}>
              <button style={buttons.primary} onClick={() => setPhase('done')}>Continue</button>
              {skip}
            </div>
          </>
        )}

        {phase === 'done' && (
          <>
            <h1 style={styles.title}>You're all set</h1>
            <p style={styles.text}>
              Your files are being added in the background, and the bar at the bottom of the window shows how far along it is.
              Try asking about something in your files, like when a bill is due or where you parked.
            </p>
            <div style={styles.actions}>
              <button style={buttons.primary} onClick={onFinish} data-testid="onboarding-finish">Start searching</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
