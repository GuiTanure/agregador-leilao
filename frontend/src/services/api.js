const API_BASE_URL = '/api';

const buildQuery = (filters = {}) => {
  const params = new URLSearchParams();
  const mapping = {
    state: 'uf', city: 'cidade', propertyType: 'tipo', bedrooms: 'quartos',
    parkingSpaces: 'vagas', financing: 'financiamento', auctionType: 'modalidade',
    minDiscount: 'descontoMin', minPrice: 'precoMin', maxPrice: 'precoMax',
    page: 'pagina', pageSize: 'limite', sort: 'ordem',
  };

  Object.entries(filters).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      params.set(mapping[key] || key, value);
    }
  });
  return params;
};

export const getProperties = async (filters = {}) => {
  const response = await fetch(`${API_BASE_URL}/imoveis?${buildQuery(filters)}`);
  if (!response.ok) throw new Error('Falha ao buscar imóveis');
  const data = await response.json();
  return {
    properties: data.resultados || [],
    total: data.total || 0,
    page: data.pagina || 1,
    pageSize: data.limite || filters.pageSize || 20,
  };
};

export const getProperty = async (id) => {
  const response = await fetch(`${API_BASE_URL}/imovel/${id}`);
  if (!response.ok) throw new Error('Falha ao buscar imóvel');
  return response.json();
};

export const getFilterOptions = async (uf = '') => {
  const statesResponse = await fetch(`${API_BASE_URL}/ufs`);
  if (!statesResponse.ok) throw new Error('Falha ao buscar estados');
  const statesData = await statesResponse.json();

  let cities = [];
  if (uf) {
    const citiesResponse = await fetch(`${API_BASE_URL}/cidades/${uf.toLowerCase()}`);
    if (!citiesResponse.ok) throw new Error('Falha ao buscar cidades');
    const citiesData = await citiesResponse.json();
    cities = citiesData.cidades || [];
  }

  return {
    states: statesData.ufs || [],
    cities,
    propertyTypes: [
      { value: 'apartamento', label: 'Apartamento' }, { value: 'casa', label: 'Casa' },
      { value: 'sobrado', label: 'Sobrado' }, { value: 'terreno', label: 'Terreno' },
      { value: 'predio', label: 'Prédio' }, { value: 'sala-comercial', label: 'Sala comercial' },
      { value: 'loja', label: 'Loja' }, { value: 'galpao', label: 'Galpão' },
      { value: 'comercial', label: 'Comercial' }, { value: 'rural', label: 'Rural' },
      { value: 'outros', label: 'Outros' },
    ],
    auctionTypes: [
      { value: 'leilao-sfi', label: 'Leilão SFI' },
      { value: 'licitacao-aberta', label: 'Licitação aberta' },
      { value: 'venda-direta-online', label: 'Venda direta online' },
      { value: 'venda-online', label: 'Venda online' },
    ],
  };
};

export const scrapeProperties = async () => {
  throw new Error('A atualização é feita automaticamente pela API pública.');
};
