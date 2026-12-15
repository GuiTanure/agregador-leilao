export const getPropertyHistory = async (id, { url, modality } = {}) => {
  const params = new URLSearchParams();
  if (url) params.set('url', url);
  if (modality) params.set('modalidade', modality);
  const query = params.toString();
  const response = await fetch(`/api/imovel/${encodeURIComponent(id)}/historico${query ? `?${query}` : ''}`);
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.detail || 'Falha ao buscar histórico de preços');
  }
  return response.json();
};
