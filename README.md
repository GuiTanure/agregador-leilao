# Agregador de Leilões

Aplicação para consultar imóveis de leilões. O projeto contém:

- `backend/`: API em Python com FastAPI e persistência em MongoDB.
- `frontend/`: interface web em React + Vite.

## Executar frontend e backend juntos

São necessários dois terminais.

usando: https://www.imoveisleilaobrasil.com.br/api?utm_source=chatgpt.com
AVALIAR: https://github.com/Zalkya/zalkia-leiloes?utm_source=chatgpt.com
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

O banco utilizado é `real_estate_auctions` e a coleção é `properties`.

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
