import { useState } from 'react';
import { areasWithPyeong, supplyRangeLabel } from '../utils/areaType';

function ApartmentCard({
  apartment, dealCount, leaseCount, listingsLoading, isFavorite, onToggleFavorite, onDelete,
  alertsConfigured, alertOn, onToggleAlert, alertBusy, alertNote,
}) {
  const info = apartment.naverInfo;
  const photo = apartment.photoUrl || `/apt/${apartment.id}.jpg`;
  const [photoOpen, setPhotoOpen] = useState(false);

  return (
    <div className="apt-card">
      <div className="apt-card-header">
        <div className="apt-card-title">
          <h2>{apartment.name}</h2>
          <button
            type="button"
            className={`fav-toggle ${isFavorite ? 'on' : ''}`}
            onClick={onToggleFavorite}
            aria-pressed={isFavorite}
            aria-label={isFavorite ? '즐겨찾기 해제' : '즐겨찾기 추가'}
            title={isFavorite ? '즐겨찾기 해제' : '즐겨찾기 추가'}
          >
            {isFavorite ? '★' : '☆'}
          </button>
          {alertsConfigured && (
            <button
              type="button"
              className={`alert-toggle ${alertOn ? 'on' : ''} ${alertBusy ? 'busy' : ''}`}
              onClick={onToggleAlert}
              disabled={alertBusy}
              aria-busy={alertBusy}
              aria-pressed={alertOn}
              aria-label={alertOn ? '실거래 알림 끄기' : '실거래 알림 켜기'}
              title={alertOn ? '실거래 알림 끄기' : '새 실거래를 매일 10:30에 텔레그램으로 알림'}
            >
              🔔
            </button>
          )}
          {alertsConfigured && (alertBusy || alertNote) && (
            <span className={`alert-note ${alertNote?.error ? 'error' : ''}`} role="status">
              {alertBusy ? '설정 중…' : alertNote.text}
            </span>
          )}
          <span className="apt-location">{apartment.gu} {apartment.dong}</span>
          {onDelete && (
            <button type="button" className="apt-delete" onClick={onDelete}>삭제</button>
          )}
        </div>
        <img
          className="apt-photo"
          src={photo}
          alt={apartment.name}
          loading="lazy"
          onClick={() => setPhotoOpen(true)}
          onError={(e) => { e.currentTarget.style.display = 'none'; }}
        />
      </div>

      {photoOpen && (
        <div className="photo-overlay" onClick={() => setPhotoOpen(false)}>
          <img
            className="photo-overlay-img"
            src={photo}
            alt={apartment.name}
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
      {info ? (
        <div className="apt-card-body">
          <div className="apt-stat">
            <span className="label">주소</span>
            <span className="value">{info.address}</span>
          </div>
          <div className="apt-stat">
            <span className="label">세대수</span>
            <span className="value">{info.totalHouseholdCount}세대</span>
          </div>
          {(info.highFloor || info.lowFloor) && (
            <div className="apt-stat">
              <span className="label">층수</span>
              <span className="value">{info.lowFloor}~{info.highFloor}층</span>
            </div>
          )}
          <div className="apt-stat">
            <span className="label">입주</span>
            <span className="value">{info.useApproveYmd}</span>
          </div>
          {info.builder && (
            <div className="apt-stat">
              <span className="label">건설사</span>
              <span className="value">{info.builder}</span>
            </div>
          )}
          {(info.areas || info.areasSupply) && (
            <div className="apt-stat">
              <span className="label">면적</span>
              <span className="value">{info.areasSupply ? supplyRangeLabel(info.areasSupply) : areasWithPyeong(info.areas)}</span>
            </div>
          )}
          <div className="apt-stat">
            <span className="label">매매 매물</span>
            <span className="value highlight">
              {listingsLoading ? '...' : `${dealCount}건`}
            </span>
          </div>
          <div className="apt-stat">
            <span className="label">전세 매물</span>
            <span className="value">
              {listingsLoading ? '...' : `${leaseCount}건`}
            </span>
          </div>
        </div>
      ) : (
        <p className="loading-text">단지 정보를 불러오는 중...</p>
      )}
    </div>
  );
}

export default ApartmentCard;
