# Agregador de Leilões

Aplicação para consultar imóveis de leilões. O projeto contém:

- `backend/`: API em Python com FastAPI e persistência em MongoDB.
- `frontend/`: interface web em React + Vite.

## Executar frontend e backend juntos

São necessários dois terminais.

usando: https://www.imoveisleilaobrasil.com.br/api?utm_source=chatgpt.com
AVALIAR: https://github.com/Zalkya/zalkia-leiloes?utm_source=chatgpt.com
IPTU: https://iptuapi.com.br/
PTAM: https://datam2.com.br/desenvolvedores?utm_source=chatgpt.com
GEOCODER: https://geocoder.pbh.gov.br/geocoder/?utm_source=chatgpt.com
https://venda-imoveis.caixa.gov.br/fotos/F844440251460321.jpg


Terminal 1:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Terminal 2:

```powershell
cd frontend
npm run dev
```

Terminal 3:

```powershell
cd backend
python -m app.workers.market_analysis
```

## Pré-requisitos

- Python 3.10 ou superior
- Node.js 18 ou superior e npm
- MongoDB é opcional para consultar imóveis, mas necessário para persistir o histórico

## Backend

### Instalação

No diretório do projeto, crie e ative um ambiente virtual:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Instale as dependências listadas no projeto e as dependências usadas pelo código do scraper:

```powershell
python -m pip install -r requirements.txt
python -m pip install motor httpx beautifulsoup4 lxml
```

> `motor`, `httpx`, `beautifulsoup4` e `lxml` são importados pelo backend, mas ainda não estão listados em `backend/requirements.txt`.

### Banco de dados (opcional)

Para apenas consultar imóveis e imagens, o MongoDB não é necessário. Para guardar leilões e histórico de preços, configure o MongoDB; a listagem continua disponível se a gravação falhar.

Se quiser usar essas rotas, inicie o MongoDB localmente. Por padrão, a aplicação usa:

```text
mongodb://localhost:27017
```

Para usar outra conexão, defina a variável `MONGO_DETAILS` antes de iniciar a API:

```powershell
$env:MONGO_DETAILS = "mongodb://usuario:senha@host:27017"
```

O backend usa o banco `agregador-leilao` e cria as coleções e índices necessários ao iniciar.

### Executar a API

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Quando a API estiver disponível, a documentação automática do FastAPI estará em:

- Swagger: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

As rotas previstas no código são:

- `GET /properties/`
- `GET /properties/filters`
- `GET /properties/{id}`
- `POST /scraper/scrape`

### Situação atual do backend

O arquivo `backend/main.py` é uma aplicação mínima que expõe apenas `GET /`. Para usar as rotas de imóveis e scraper, o comando correto é o que aponta para `app.main:app`, mostrado acima.

O endpoint `POST /scraper/scrape` coleta a API pública e grava os imóveis e o histórico de preços no MongoDB.

## Frontend

Em outro terminal:

```powershell
cd frontend
npm install
npm run dev
```

Abra a URL exibida pelo Vite, normalmente http://localhost:5173.

Para gerar a versão de produção:

```powershell
cd frontend
npm run build
npm run preview
```



## API usada pelo frontend

O frontend consulta o backend local em `/api`. Ao buscar imóveis, o backend grava os registros e snapshots de preço no MongoDB; as imagens continuam sendo resolvidas em memória a partir do `linkOficial`.

O backend local continua disponível para a API própria e para o scraper da Caixa, mas não é necessário para carregar os imóveis no frontend atual.

## Fluxo esperado

```text
API pública -> scraper -> MongoDB -> API FastAPI -> frontend React
```

O scraper da Caixa é acionado pela rota `POST /scraper/scrape` e os imóveis são consultados pela rota `GET /properties/`.

## Análise de mercado com ITBI de Belo Horizonte

A API apenas grava cada pedido de análise na coleção `market_analyses` e responde imediatamente. Um processo worker separado consome a fila e grava o resultado no MongoDB. Assim, fechar o popup, navegar para outra página ou reiniciar o Uvicorn com `--reload` não cancela a análise. Inicie também este worker em outro terminal, a partir da pasta `backend`, mantendo o mesmo `.env`/`MONGO_DETAILS`:

```powershell
python -m app.workers.market_analysis
```

O worker retoma tarefas `running` abandonadas após dez minutos sem atualização. Se o worker estiver parado, as novas análises permanecem na fila do MongoDB até ele voltar.

Cada card tem os botões **Histórico** e **Análise** lado a lado. A análise usa o imóvel e os eventos da Caixa já persistidos no MongoDB, e transações efetivas do conjunto público `itbi-relatorios` da PBH via CKAN.

Rotas adicionadas:

- `POST /api/imovel/{property_id}/analise` inicia ou reutiliza uma análise em andamento e responde com `analysis_id`.
- `GET /api/analises/{analysis_id}` consulta status e resultado.
- `GET /api/analises/{analysis_id}/comparaveis` consulta critérios e transações usadas.
- `POST /api/itbi/import` inicia atualização incremental independente.
- `GET /api/itbi/import/status` mostra recursos, status e contagens da importação.

O backend descobre os CSVs pelo `package_show`, usa Datastore paginado quando ativo e CSV como alternativa, preserva cada linha em `raw_data` e faz upsert por fingerprint do recurso/linha. `market_data_imports` guarda progresso, importados, duplicados e falhas; recursos sem alteração não são baixados novamente. Uma análise consulta até cinco anos para permitir ampliar a janela quando faltarem comparáveis.

As coleções de análise são `market_transactions`, `market_data_imports`, `market_analyses` e `market_geocodes`. A seleção exige o mesmo tipo e prioriza o bairro do imóvel, com faixas progressivas de área de ±20%, ±30% e ±40%, primeiro em três anos e depois em cinco. O arquivo `backend/app/data/bairros_por_regional.json` restringe todas as consultas de comparáveis aos bairros do mesmo território regional (por exemplo, NO4); quando o bairro não consta no mapa, a busca fica limitada ao próprio bairro. Cada grupo usa no máximo 20 transações, selecionadas por similaridade e distribuídas entre edifícios. Havendo ao menos uma transação válida, o sistema calcula uma estimativa e comunica a confiança conforme quantidade e diversidade da amostra. Se ainda faltarem comparáveis, pode geocodificar até 30 endereços por análise, sempre dentro do mesmo território regional: bairros até 3 km entram como próximos; a região ampliada exige distância de até 5 km e zona de uso coincidente. A referência também se limita a bairros desse mesmo território e nunca entra silenciosamente na estimativa principal.

O preço por m² usa somente `Valor Declarado`; `Valor Base de Cálculo` permanece separado. A pontuação de similaridade combina localização (40%), metragem (25%), recência (20%) e padrão construtivo (15%), redistribuindo pesos de características ausentes. O peso bruto por edifício combina a similaridade média com a raiz quadrada da quantidade de transações, reduzindo a influência de vendas correlacionadas sem igualar automaticamente edifícios com amostras de tamanhos diferentes. Com quatro ou mais edifícios distintos, cada um tem limite de 25%. A média ponderada por m² é a estimativa principal; média simples e mediana são indicadores secundários. A interface também mostra a média dos valores totais declarados dos comparáveis, separada da estimativa calculada para a área privativa do imóvel analisado. A geocodificação usa Nominatim do OpenStreetMap somente sob demanda, a no máximo uma consulta por segundo e até 30 endereços por análise, com cache em `market_geocodes`; `NOMINATIM_URL` permite trocar o provedor sem alterar o algoritmo. O endereço e as coordenadas retornadas ficam armazenados para reutilização. Consulte a [política de uso do Nominatim](https://operations.osmfoundation.org/policies/nominatim/) e atribua dados ao [OpenStreetMap](https://www.openstreetmap.org/copyright).

## Estrutura principal

```text
backend/
├── app/
│   ├── models/       # Modelos de dados
│   ├── routes/       # Rotas da API
│   ├── scraper/      # Scrapers
│   ├── services/     # Regras de negócio
│   └── db.py         # Conexão com MongoDB
└── main.py           # Aplicação mínima

frontend/
├── src/
│   ├── components/   # Componentes React
│   ├── hooks/        # Hooks de estado e consulta
│   ├── pages/        # Telas
│   ├── services/     # Cliente da API
│   └── styles/       # Estilos globais
└── package.json
```
