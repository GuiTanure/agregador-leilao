export const getPropertyHistory = async (id) => {
  const response = await fetch(`/api/imovel/${encodeURIComponent(id)}/historico`);
  if (!response.ok) throw new Error('Falha ao buscar histórico de preços');
  return response.json();
};
