import { BrowserRouter, Routes, Route, Link } from 'react-router-dom';
import { useState, useEffect } from 'react';
import apiClient from './api/client';
import UploadPage from './pages/UploadPage';
import RecordingDetailPage from './pages/RecordingDetailPage';
import './App.css';

interface HealthStatus {
  status: string;
  environment: string;
}

function HomePage() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiClient
      .get<HealthStatus>('/health')
      .then((res) => setHealth(res.data))
      .catch(() =>
        setError('Backend unreachable — start the FastAPI server and refresh.')
      );
  }, []);

  return (
    <main style={{ fontFamily: 'sans-serif', padding: '2rem' }}>
      <h1>LUGIA</h1>
      <p>Personal Voice-to-Action Safety Assistant</p>
      <hr />
      <h2>Backend Status</h2>
      {health && (
        <p>✅ Connected — <code>{health.status}</code> ({health.environment})</p>
      )}
      {error && <p style={{ color: 'crimson' }}>⚠ {error}</p>}
      {!health && !error && <p>Checking backend…</p>}
      <hr />
      <p><Link to="/upload">→ Upload a recording</Link></p>
    </main>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/upload" element={<UploadPage />} />
        <Route path="/recordings/:id" element={<RecordingDetailPage />} />
      </Routes>
    </BrowserRouter>
  );
}
