import axios from 'axios';

const api = axios.create({ baseURL: '/api' });

export const fetchApartments = () => api.get('/apartments').then(r => r.data);

export const fetchTransactions = (aptId, months = 12) =>
  api.get(`/transactions/${aptId}`, { params: { months } }).then(r => r.data);

export const fetchFavorites = () => api.get('/favorites').then(r => r.data.favorites);

export const setFavorite = (aptId, on) =>
  api.request({ url: `/favorites/${aptId}`, method: on ? 'put' : 'delete' })
    .then(r => r.data.favorites);

// 단지 새로고침: 시작(POST) / 진행 상태(GET). 429(쿨다운·다른 단지 수집 중)도 본문을 그대로 돌려줌
export const startRefresh = (aptId) =>
  api.post(`/refresh/${aptId}`, null, { validateStatus: (s) => s === 200 || s === 429 })
    .then(r => r.data);

export const fetchRefreshStatus = (aptId) => api.get(`/refresh/${aptId}`).then(r => r.data);

export const fetchListings = (aptId) =>
  api.get(`/listings/${aptId}`, { timeout: 30000 }).then(r => r.data);

// 단지 추가 (화면에서 검색 → 실거래가 이름 확인 → 추가). 에러 응답의 error 문구를 그대로 던진다.
const errorText = (e) => e?.response?.data?.error || '잠시 뒤 다시 시도해 주세요';
const withError = (p) => p.catch((e) => { throw new Error(errorText(e)); });

export const searchComplexes = (q) =>
  withError(api.get('/apartments/search', { params: { q }, timeout: 40000 }).then(r => r.data.results));

export const fetchNameCandidates = (complexNo, query) =>
  withError(api.post('/apartments/candidates', { complexNo, query }, { timeout: 60000 }).then(r => r.data));

export const addApartment = (complexNo, query, searchNames, buildYear) =>
  withError(api.post('/apartments', { complexNo, query, searchNames, buildYear }, { timeout: 60000 })
    .then(r => r.data));

export const deleteApartment = (id) => withError(api.delete(`/apartments/${id}`).then(r => r.data));

// 화면에서 추가한 단지 수와 상한 { custom, max }
export const fetchAddLimits = () => api.get('/apartments/limits').then(r => r.data);

// 실거래 텔레그램 알림(🔔): { configured, ids }
export const fetchAlerts = () => api.get('/alerts').then(r => r.data);

export const setAlert = (aptId, on) =>
  withError(api.request({ url: `/alerts/${aptId}`, method: on ? 'put' : 'delete', timeout: 30000 })
    .then(r => r.data.ids));
