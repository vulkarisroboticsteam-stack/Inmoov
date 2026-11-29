import { useState } from 'react';
import '../styles/StatusPanel.css';
import { IconInstagram, IconRefresh, IconClose, IconCamera, IconReset } from './Icons';
import FingerTracking from './FingerTracking';
import CameraModal from './CameraModal';
import MotionNameModal from './MotionNameModal';
import MotionDeleteModal from './MotionDeleteModal';
import MotionDropdown from './MotionDropdown';

export default function StatusPanel({
  data,
  fingers,
  wristAngle,
  cameraList,
  cameraIndex,
  onCameraChange,
  onReconnectBle,
  onDisconnectBle,
  onResetPosition,
  onStartRecording,
  onStopRecording,
  onStartPlayback,
  onStopPlayback,
  onMotionModeChange,
  motionList,
  motionLoading,
  motionLoadError,
  onReloadMotions,
  motionName,
  onMotionNameChange,
  onSelectMotion,
  onRenameMotion,
  onDeleteMotion,
  onClearMotionError,
  motionError,
  onToggleFinger,
  onToggleFingerDirection,
  onToggleGesture,
  onMaintenanceModeChange,
  onMaintenanceFingerChange,
  controlBusy,
  controlError,
  desktopInfo,
  updateStatus,
  onCheckForUpdates,
  onInstallUpdate
}) {
  const [isCameraModalOpen, setIsCameraModalOpen] = useState(false);
  const [isMotionNameModalOpen, setIsMotionNameModalOpen] = useState(false);
  const [isMotionDeleteModalOpen, setIsMotionDeleteModalOpen] = useState(false);
  const [motionModalMode, setMotionModalMode] = useState('create');
  const appVersion = import.meta.env.VITE_APP_VERSION;
  const selectedMotion = motionList.find((motion) => motion.id === data.selected_motion_id);
  const isMaintenanceMode = data.control_mode === 'maintenance';
  const currentGesture = /^\$[01]{5},\d{3}$/.test(data.fingers_str || '')
    ? data.fingers_str.slice(0, 6)
    : null;
  const blockedGestures = data.blocked_gestures || [];
  const currentGestureBlocked = currentGesture && blockedGestures.includes(currentGesture);

  const handleConfirmMotionModal = async () => {
    const result = motionModalMode === 'rename'
      ? await onRenameMotion(data.selected_motion_id, motionName)
      : await onStartRecording();
    if (result) setIsMotionNameModalOpen(false);
  };

  const handleOpenMotionNameModal = () => {
    onClearMotionError();
    setMotionModalMode('create');
    onMotionNameChange('');
    setIsMotionNameModalOpen(true);
  };

  const handleOpenRenameModal = () => {
    if (!data.selected_motion_id) return;
    onClearMotionError();
    setMotionModalMode('rename');
    onMotionNameChange(data.selected_motion_name || '');
    setIsMotionNameModalOpen(true);
  };

  const handleOpenDeleteModal = () => {
    if (!selectedMotion) return;
    onClearMotionError();
    setIsMotionDeleteModalOpen(true);
  };

  const handleConfirmDelete = async () => {
    if (!selectedMotion) return null;
    const result = await onDeleteMotion(selectedMotion.id);
    if (result) setIsMotionDeleteModalOpen(false);
    return result;
  };

  const describeGesture = (gesture) => {
    const names = fingers
      .filter((_, index) => gesture[index + 1] === '1')
      .map((finger) => finger.name.toLowerCase());
    return names.length ? names.join(' + ') : 'Punho fechado';
  };

  const outputBits = /^[01]{5}$/.test(data.output_fingers || '')
    ? data.output_fingers
    : '11111';
  const updateIsBusy = ['checking', 'available', 'downloading'].includes(updateStatus.status);
  const updateButtonLabel = updateStatus.status === 'downloaded'
    ? 'Reiniciar para atualizar'
    : updateStatus.status === 'checking'
      ? 'Verificando…'
      : updateStatus.status === 'downloading'
        ? `Baixando ${Math.round(updateStatus.percent || 0)}%`
        : desktopInfo?.platform === 'darwin' || updateStatus.status === 'manual'
          ? 'Abrir releases'
          : 'Verificar atualizações';

  const getUpdateMessage = () => {
    const version = updateStatus.version ? `v${updateStatus.version}` : null;
    switch (updateStatus.status) {
      case 'checking':
        return 'Consultando a release estável do GitHub…';
      case 'available':
        return `${version || 'Nova versão'} encontrada. O download começou.`;
      case 'downloading':
        return `Baixando ${version || 'atualização'}…`;
      case 'downloaded':
        return `${version || 'Atualização'} pronta para instalar.`;
      case 'not-available':
        return `Você já está na versão mais recente${version ? ` (${version})` : ''}.`;
      case 'manual':
        return 'No macOS, baixe a release e substitua o aplicativo manualmente.';
      case 'error':
        return updateStatus.message || 'Não foi possível consultar as releases do GitHub.';
      default:
        return desktopInfo?.isPackaged
          ? `Versão atual v${desktopInfo.version || appVersion}.`
          : 'Atualizações disponíveis na versão instalada do aplicativo.';
    }
  };

  return (
    <aside className="status-panel">
      {/* HEADER */}
      <div className="panel-header">
        <div className="brand-section">
          <img src="/logo_vulkaris.png" alt="Logo" className="brand-logo" />
          <div className="brand-titles">
            <div className="brand-title-row">
              <h1 className="gradient-text">INMOOV HUB</h1>
              <span className="app-version" aria-label={`Versão ${appVersion}`}>v{appVersion}</span>
            </div>
            <p>Painel de Controle Biométrico</p>
          </div>
        </div>
        <div className="header-actions">
          <button 
            className="camera-btn" 
            onClick={() => setIsCameraModalOpen(true)} 
            title="Selecionar dispositivo de vídeo" 
            aria-label="Câmera"
          >
            <IconCamera size={20} />
          </button>
          <a href="https://instagram.com/vulkaris_robotics" target="_blank" rel="noopener noreferrer" className="ig-link" aria-label="Instagram Vulkaris">
            <IconInstagram size={20} />
          </a>
        </div>
      </div>

      {desktopInfo && (
        <div className="app-update-bar">
          <div className="app-update-copy">
            <span className="status-label">Atualização</span>
            <p
              className={`app-update-message ${updateStatus.status === 'error' ? 'app-update-message--error' : ''}`}
              role={updateStatus.status === 'error' ? 'alert' : 'status'}
              aria-live={updateStatus.status === 'error' ? 'assertive' : 'polite'}
            >
              {getUpdateMessage()}
            </p>
            {updateStatus.status === 'downloading' && (
              <div
                className="app-update-progress"
                role="progressbar"
                aria-label="Progresso do download da atualização"
                aria-valuemin="0"
                aria-valuemax="100"
                aria-valuenow={Math.round(updateStatus.percent || 0)}
              >
                <span style={{ width: `${Math.min(100, Math.max(0, updateStatus.percent || 0))}%` }} />
              </div>
            )}
          </div>
          <button
            type="button"
            className="app-update-btn"
            onClick={updateStatus.status === 'downloaded' ? onInstallUpdate : onCheckForUpdates}
            disabled={!desktopInfo.isPackaged || updateIsBusy}
          >
            <IconRefresh size={16} />
            <span>{updateButtonLabel}</span>
          </button>
        </div>
      )}

      <div className="divider"></div>

      {/* BLE STATUS CARD */}
      <div className="glass-card status-card">
        <div className="status-row">
          <span className="status-label">Sistema BLE</span>
          <div className="ble-controls">
            <div className={`badge ble-badge ${data.ble_connected ? 'ble-connected' : data.ble_searching ? 'ble-searching' : 'ble-disconnected'}`}>
              <div className="ble-dot"></div>
              {data.ble_connected ? 'CONECTADO' : data.ble_searching ? 'PROCURANDO...' : 'DESCONECTADO'}
            </div>
            {!data.ble_connected && !data.ble_searching && (
              <button className="btn-icon" onClick={onReconnectBle} title="Tentar reconectar" aria-label="Reconectar">
                <IconRefresh size={18} />
              </button>
            )}
            {data.ble_connected && (
              <button className="btn-icon btn-danger" onClick={onDisconnectBle} title="Desconectar" aria-label="Desconectar">
                <IconClose size={18} />
              </button>
            )}
          </div>
        </div>

        {data.ble_error && (
          <div className="ble-error-box">
            <strong>Erro BLE:</strong> {data.ble_error.includes("Bluetooth radio is not powered on") || data.ble_error.includes("POWERED_OFF")
              ? "O Bluetooth está desativado no Windows. Ative o Bluetooth nas configurações do seu computador e tente reconectar."
              : data.ble_error}
          </div>
        )}

        <div className="status-row mt-3">
          <span className="status-label">Câmera FPS</span>
          <span className="fps-value">{data.fps}</span>
        </div>
      </div>

      {/* PER-FINGER TRACKING CONTROL */}
      <div className="glass-card finger-control-card">
        <div className="control-card-heading">
          <div>
            <span className="status-label">Controle dos dedos</span>
            <p className="control-card-copy">Desative dedos ou inverta a direção dos motores individualmente.</p>
          </div>
        </div>
        <div className="finger-control-list">
          {fingers.map((finger, index) => (
            <div className="finger-control-row" key={finger.name}>
              <div className="finger-control-name">
                <span className={`finger-state-dot ${finger.disabled ? 'finger-state-dot--disabled' : ''}`} />
                <span>{finger.name}</span>
                {finger.disabled && <span className="finger-disabled-label">DESATIVADO</span>}
                {finger.inverted && <span className="finger-inverted-label">INV</span>}
              </div>
              <div className="finger-control-actions">
                <button
                  type="button"
                  className={`motor-direction-btn ${finger.inverted ? 'motor-direction-btn--inverted' : ''}`}
                  onClick={() => onToggleFingerDirection(index)}
                  disabled={controlBusy}
                  aria-pressed={finger.inverted}
                  title={finger.inverted
                    ? `Restaurar a direção normal do motor do dedo ${finger.name}`
                    : `Inverter a direção do motor do dedo ${finger.name}`}
                >
                  {finger.inverted ? 'Normal' : 'Inverter'}
                </button>
                <button
                  type="button"
                  className={`finger-toggle-btn ${finger.disabled ? 'finger-toggle-btn--enabled' : ''}`}
                  onClick={() => onToggleFinger(index)}
                  disabled={controlBusy}
                  aria-pressed={finger.disabled}
                  title={finger.disabled
                    ? 'Reativar o controle automático deste dedo'
                    : 'Manter este dedo na última posição durante o controle automático'}
                >
                  {finger.disabled ? 'Ativar' : 'Desativar'}
                </button>
              </div>
            </div>
          ))}
        </div>
        <p className="control-card-footnote">A inversão troca levantar e abaixar para o motor e fica salva. Dedos desativados mantêm a última posição, mas ainda podem ser movidos no modo de manutenção.</p>
      </div>

      {/* BLOCK GESTURES */}
      <div className="glass-card gesture-control-card">
        <div className="control-card-heading">
          <div>
            <span className="status-label">Gestos bloqueados</span>
            <p className="control-card-copy">Uma pose bloqueada não será enviada pelo rastreamento ao vivo.</p>
          </div>
          <span className="gesture-count">{blockedGestures.length}</span>
        </div>
        <button
          type="button"
          className={`gesture-current-btn ${currentGestureBlocked ? 'gesture-current-btn--blocked' : ''}`}
          onClick={() => currentGesture && onToggleGesture(currentGesture)}
          disabled={!currentGesture || controlBusy || data.control_mode === 'maintenance' || data.motion_mode !== 'realtime'}
        >
          {currentGesture
            ? `${currentGestureBlocked ? 'Liberar' : 'Bloquear'} gesto atual · ${describeGesture(currentGesture)}`
            : 'Mostre uma mão para bloquear um gesto'}
        </button>
        {blockedGestures.length > 0 ? (
          <div className="blocked-gesture-list">
            {blockedGestures.map((gesture) => (
              <div className="blocked-gesture-row" key={gesture}>
                <div>
                  <span className="blocked-gesture-name">{describeGesture(gesture)}</span>
                  <code>{gesture}</code>
                </div>
                <button
                  type="button"
                  className="gesture-remove-btn"
                  onClick={() => onToggleGesture(gesture)}
                  disabled={controlBusy}
                  aria-label={`Desbloquear gesto ${describeGesture(gesture)}`}
                >
                  Desbloquear
                </button>
              </div>
            ))}
          </div>
        ) : (
          <p className="control-card-footnote">Nenhum gesto bloqueado.</p>
        )}
      </div>

      {/* MAINTENANCE MODE */}
      <div className={`glass-card maintenance-card ${isMaintenanceMode ? 'maintenance-card--active' : ''}`}>
        <div className="control-card-heading">
          <div>
            <span className="status-label">Modo de manutenção</span>
            <p className="control-card-copy">Controle cada dedo sem usar a câmera.</p>
          </div>
          <span className={`maintenance-indicator ${isMaintenanceMode ? 'maintenance-indicator--active' : ''}`}>
            {isMaintenanceMode ? 'ATIVO' : 'DESATIVADO'}
          </span>
        </div>
        <button
          type="button"
          className={`maintenance-toggle-btn ${isMaintenanceMode ? 'maintenance-toggle-btn--active' : ''}`}
          onClick={() => onMaintenanceModeChange(!isMaintenanceMode)}
          disabled={controlBusy}
        >
          {isMaintenanceMode ? 'Sair da manutenção' : 'Entrar em manutenção'}
        </button>
        {isMaintenanceMode && (
          <div className="maintenance-finger-list">
            {fingers.map((finger, index) => (
              <div className="maintenance-finger-row" key={finger.name}>
                <span>{finger.name}</span>
                <div className="maintenance-finger-actions">
                  <button
                    type="button"
                    className={`maintenance-finger-btn ${outputBits[index] === '1' ? 'maintenance-finger-btn--selected' : ''}`}
                    onClick={() => onMaintenanceFingerChange(index, true)}
                    disabled={controlBusy}
                    aria-pressed={outputBits[index] === '1'}
                  >
                    Levantar
                  </button>
                  <button
                    type="button"
                    className={`maintenance-finger-btn ${outputBits[index] === '0' ? 'maintenance-finger-btn--selected' : ''}`}
                    onClick={() => onMaintenanceFingerChange(index, false)}
                    disabled={controlBusy}
                    aria-pressed={outputBits[index] === '0'}
                  >
                    Abaixar
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {controlError && <div className="control-request-error" role="alert">{controlError}</div>}

      {/* MOTION RECORDING / PLAYBACK */}
      <div className={`glass-card motion-card ${data.motion_mode === 'recorded' ? 'motion-card--recorded' : ''}`}>
        <div className="motion-card-header">
          <div>
            <span className="status-label">Controle de Movimento</span>
            <p className="motion-subtitle">
              {data.recording
                ? 'Gravando o movimento da câmera'
                : data.motion_mode === 'recorded'
                  ? 'Repetindo a sequência gravada'
                  : 'Controle pela mão em tempo real'}
            </p>
          </div>
          <span className={`motion-status-dot ${data.recording ? 'motion-status-dot--recording' : ''}`}></span>
        </div>

        <div className="motion-mode-toggle" role="group" aria-label="Modo de controle">
          <button
            type="button"
            className={`motion-mode-btn ${data.motion_mode === 'realtime' ? 'motion-mode-btn--active' : ''}`}
            onClick={() => onMotionModeChange('realtime')}
            disabled={isMaintenanceMode}
          >
            Ao vivo
          </button>
          <button
            type="button"
            className={`motion-mode-btn ${data.motion_mode === 'recorded' ? 'motion-mode-btn--active motion-mode-btn--recorded' : ''}`}
            onClick={() => onMotionModeChange('recorded')}
            disabled={isMaintenanceMode || data.recording || !data.has_recording}
          >
            Gravado
          </button>
        </div>

        <div className="motion-meta">
          <span>{motionLoading
            ? 'Carregando comandos salvos...'
            : data.has_recording
            ? `${Number(data.recorded_duration || 0).toFixed(1)} s gravados`
            : motionList.length > 0
              ? `${motionList.length} comando(s) salvo(s) — selecione um`
              : 'Nenhum movimento salvo'}</span>
          {data.has_recording && <span>{data.recorded_count} poses</span>}
        </div>

        <div className="motion-selector">
          <span className="motion-selector-label">Comando salvo</span>
          <MotionDropdown
            motionList={motionList}
            value={data.selected_motion_id || ''}
            onSelect={onSelectMotion}
            loading={motionLoading}
            disabled={isMaintenanceMode || data.recording || motionLoading || motionList.length === 0}
          />
          <div className="motion-crud-actions">
            <button
              type="button"
              className="motion-crud-btn"
              onClick={handleOpenRenameModal}
              disabled={isMaintenanceMode || data.recording || !data.selected_motion_id}
            >
              Renomear
            </button>
            <button
              type="button"
              className="motion-crud-btn motion-crud-btn--danger"
              onClick={handleOpenDeleteModal}
              disabled={isMaintenanceMode || data.recording || !data.selected_motion_id}
            >
              Excluir
            </button>
          </div>
        </div>

        {motionLoadError && (
          <div className="motion-library-error" role="alert">
            <span>{motionLoadError}</span>
            <button type="button" onClick={onReloadMotions}>Tentar novamente</button>
          </div>
        )}

        <div className="motion-actions">
          <button
            type="button"
            className={`motion-action-btn ${data.recording ? 'motion-action-btn--stop' : 'motion-action-btn--record'}`}
            onClick={data.recording ? onStopRecording : handleOpenMotionNameModal}
            disabled={isMaintenanceMode}
          >
            <span className="motion-action-icon">{data.recording ? '■' : '●'}</span>
            {data.recording ? 'Parar gravação' : 'Gravar movimento'}
          </button>
          <button
            type="button"
            className="motion-action-btn motion-action-btn--play"
            onClick={data.motion_mode === 'recorded' ? onStopPlayback : onStartPlayback}
            disabled={isMaintenanceMode || data.recording || !data.has_recording}
          >
            <span className="motion-action-icon">{data.motion_mode === 'recorded' ? '■' : '▶'}</span>
            {data.motion_mode === 'recorded' ? 'Parar repetição' : 'Repetir movimento'}
          </button>
        </div>

        {motionError && <div className="motion-error">{motionError}</div>}
      </div>

      {/* FINGER TRACKING */}
      <FingerTracking data={data} fingers={fingers} wristAngle={wristAngle} />

      {/* RESET BUTTON */}
      <button 
        className="btn-reset-initial" 
        onClick={onResetPosition}
        title="Resetar para a posição inicial (todos os dedos abaixados e o pulso em 90º)"
      >
        <IconReset size={18} />
        <span>Resetar Mão</span>
      </button>

      {/* TX DATA */}
      <div className="glass-card tx-card">
        <span className="status-label accent-label">Dados Enviados (TX)</span>
        <div className={`tx-value ${data.status === 'BLOCKED' && data.motion_mode === 'realtime' ? 'tx-blocked' : ''}`}>
          {data.status === 'BLOCKED' && data.motion_mode === 'realtime' ? 'BLOQUEADO' : (data.tx_command || data.fingers_str || '---')}
        </div>
      </div>

      {/* CAMERA SELECTOR POPUP MODAL */}
      {isCameraModalOpen && (
        <CameraModal 
          cameraList={cameraList} 
          cameraIndex={cameraIndex} 
          onCameraChange={onCameraChange} 
          onClose={() => setIsCameraModalOpen(false)} 
        />
      )}

      {isMotionNameModalOpen && (
        <MotionNameModal
          name={motionName}
          onNameChange={onMotionNameChange}
          onConfirm={handleConfirmMotionModal}
          onClose={() => setIsMotionNameModalOpen(false)}
          eyebrow={motionModalMode === 'rename' ? 'Editar comando' : 'Nova gravação'}
          heading={motionModalMode === 'rename' ? 'Renomeie seu comando' : 'Nomeie seu comando'}
          description={motionModalMode === 'rename'
            ? 'Atualize o nome usado para encontrar esta sequência na biblioteca.'
            : 'Escolha um nome para identificar esta sequência na lista de comandos salvos.'}
          confirmLabel={motionModalMode === 'rename' ? 'Salvar nome' : 'Começar gravação'}
          error={motionError}
        />
      )}

      {isMotionDeleteModalOpen && selectedMotion && (
        <MotionDeleteModal
          name={selectedMotion.name}
          onConfirm={handleConfirmDelete}
          onClose={() => setIsMotionDeleteModalOpen(false)}
          error={motionError}
        />
      )}
    </aside>
  );
}
