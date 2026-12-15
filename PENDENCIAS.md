# Pendências

Snapshot feito ao fim da sessão de 2026-10-12. Cada item diz o estado, o que falta e o que decidir. Este arquivo é a única lista de pendências do projeto.

Como retomar numa sessão nova: ler este arquivo, `CLAUDE.md` e `PROJECT.md`, depois `git log --oneline -10` para ver os últimos commits.

## Retomar do zero

- **Repositório do Hugin:** `~/projects/hugo-tagger` (branch `main`, sincronizado com `origin`, último commit de código `f9551b6`).
- **Ambiente:** `.venv` com Python 3.13. Testes: `.venv/bin/python -m pytest -q -p no:cacheprovider` (768 passando). Lint: `ruff check src/hugin tests` (limpo).
- **Blog:** `~/projects/blogue-do-janio` (repositório separado). Diretórios de posts: `content/pt/post` e `content/en/post`. Último commit de keywords: `9c28e60`, já no remoto.
- **Jano (dependência `secrets-resolver`):** `~/projects/jano`. Tag `v0.7.0` publicada no GitLab. O Hugin aponta para essa tag em `pyproject.toml`.
- **Estado local (fora dos repositórios):** `~/.hugin/` (engines, perfis de links em `embeddings/*_kw.json`, estado em `state/`, log em `hugin.log`) e `~/.config/helix/` (`config.toml` com `evil = true`, `theme = "dark-synthwave"`, régua em 80 colunas; `languages.toml` com soft-wrap para Markdown).
- **Ferramentas:** `hugin` no PATH; `hx` (evil-helix 25.07.1); `$EDITOR` precisa estar exportado para o atalho `E` funcionar.

## Pendências do Hugin

### Engine por tarefa (feito em 2026-12-14)
- **O que é:** tabela `[tasks]` no `~/.hugin/engines.toml` manda cada tarefa (tags, summary, profile, rerank, anchors, suggest, news, category, research, writer, claims, verdicts, verify) para uma engine própria; tarefa fora da tabela usa a engine do `n`. Lógica em `engines.engine_for`, aplicada em `llm.call_llm(..., task=)`. Detalhes no README.
- **Decisão sobre o OmniRoute:** não implantado. O plano do Muse superestimava o lote de perfis (~87M tokens; o real é ~1–2M, uma chamada de ~3.000 caracteres por post) e ignorava que a engine principal (`gemini-sub`) é assinatura de custo fixo. Reavaliar só se a assinatura deixar de cobrir o uso.
- **Configurado (2026-12-14):** `tags`, `summary` e `profile` → `gemini` (tier gratuito do AI Studio, modelo trocado para `gemini-3.5-flash-lite`, porque o `gemini-2.5-flash` foi retirado para contas novas); o resto fica na engine do `n` (`gemini-sub`). Também dá para editar pelo TUI: `n`, depois `t`.
- **Limpeza do `engines.toml` (2026-12-14):** `cerebras1` e `gigatoken` apagadas (não serão mais usadas). Modelos trocados: `openrouter` → `anthropic/claude-haiku-5.5` (pago; restam ~US$ 2 de crédito, não 8: total 10, usados 7,98), `litellm` → `gpt-5.6-luna` (o único que o proxy oferece; timeout 120), `lmstudio` → `qwen/qwen3.8-27b` (o `google/gemma-4-26b-a4b` não está mais baixado). Todas testadas com chamada real.
- **Ainda fora do ar:** `oxit` responde 503 com corpo vazio (o próprio servidor, não o Hugin). `groq` sem chave no Jano: para usar, `set-secret groq.api_key` (o modelo `llama-3.3-70b-versatile` não deu para conferir sem chave).
- **Temperatura:** modelos que só aceitam a temperatura padrão (o `gpt-5.6-luna`) recusavam o 0.3 com 400. Agora o Hugin repete sem temperatura e lembra disso por URL e modelo.
- **Cerebras e `cache_control`:** a Cerebras recusava o system em bloco com `cache_control` (400). Agora o Hugin repete com o system como texto simples e lembra disso por URL.
- **Validar no uso real:** rótulo da engine no TUI mostrando as rotas; `hugin-profiles` sem `--engine` usando o `gemini`; qualidade de tags e resumo com o flash-lite.

### Imagens em assets/ e quebras de linha em citações (feito em 2026-12-04)
- **Raiz das imagens:** vinha sempre do `staticDir`. No blogue-do-janio as imagens ficam em `assets/images` (um render hook as serve), então o Typora não mostrava nenhuma imagem antiga e a imagem destacada aparecia quebrada. Agora a raiz vem do `[images] dir` confirmado, sem o caminho da URL (`images.site_folder`), e o `staticDir` só vale quando não há configuração. A detecção da primeira vez escolhe entre `staticDir` e `assetDir` a pasta que tem os arquivos que os posts citam. O blogue-do-janio passou a usar `dir = "assets/images"`.
- **Quebras em blockquote:** `strip_trailing_spaces` tratava a linha `> ...` seguinte como bloco novo e apagava os dois espaços sem pôr a `\`. Na sincronização de 2026-12-04 (commit `38b98e7` do blog) isso apagou 28 quebras em 7 posts (poemas e cartas citados). Corrigido no Hugin e restaurado no blog (`b5c40b4`, ainda sem push).
- **Imagem destacada trocada no Typora:** ao trocar a linha da imagem destacada por outra imagem, o Typora dá a ela o nome do arquivo como texto alternativo e às vezes a cola no primeiro parágrafo. O `take()` só separava imagem e texto quando a imagem tinha o texto alternativo "Featured image", então mantinha a imagem antiga ("the post no longer starts with it"). Agora o `show()` guarda no marcador a impressão digital do primeiro parágrafo; se o texto colado for esse parágrafo, a imagem vira a destacada. Se o primeiro parágrafo também foi editado na mesma sessão, a imagem continua no texto e o aviso aparece.
- **Validar no uso real:** abrir no Typora um post antigo com imagem destacada; colar uma imagem nova e conferir que ela vai para `assets/images/AAAA/MM`.

### translationKey em blogs multilíngues (feito em 2026-12-03)
- **Onde entra:** ao voltar do editor externo; ao salvar no editor interno (campo ao lado do `slug`, só em blog multilíngue; vazio é preenchido); e na abertura, como rede de segurança, para os posts que chegaram sem chave (um commit local, não enviado; não roda com mudanças pendentes no repositório). Lógica em `src/hugin/translation.py`.
- **Valor:** o slug (ou o nome do arquivo sem data). Chave já usada em qualquer idioma do site ganha sufixo `-2`, para não parear posts sem relação. `TBD` em post publicado é trocado; em rascunho, fica. `_index.md` fica de fora.
- **Na primeira abertura:** blogue-do-janio recebe chave em 388 posts em pt e 1 em en. No varlog, a abertura não grava enquanto houver mudanças pendentes (`about.md` estava modificado); o post novo recebe a chave ao passar pelo editor.

### 0. Inicialização: o que ainda custa tempo
- **Feito:** o modelo de embeddings roda no provider CPU, não no CoreML. Carga caiu de ~2,5s para ~0,6s; lote de 300 posts de 14s para 2,7s; um texto de 49ms para 9ms. Vetores iguais (diferença máxima 7e-5), o cache continua válido.
- **Carga em segundo plano:** com o cache em dia, `build()` não carrega mais o modelo; `preload()` o carrega numa thread enquanto a TUI abre, e `model_available()` espera essa carga. Abertura até a TUI: ~2,9s → ~0,4s no jardinagem (874 posts). Se a carga em segundo plano falhar, o erro vai para `hugin.log` e a carga é refeita em primeiro plano no primeiro uso. A primeira versão travava a abertura: silenciava o fd 2 durante a carga, e o Textual desenha a tela por ele (tela em branco, terminal em modo raw, Ctrl+C sem efeito). Corrigido e testado num pseudo-terminal. **Validar no uso real:** Outgoing logo ao abrir apenas espera.
- **Modelo padrão:** era o `intfloat/multilingual-e5-large`, que não carregava em ONNX (`ReadExternalDataForTensor ... Not a directory` no `model.onnx_data`). O padrão agora é o `paraphrase-multilingual-MiniLM-L12-v2`.

### 1. Migração para Python 3.15 (bloqueada)
- **Estado:** bloqueada. Em 2026-10-11, `torch` (2.14.1) e `onnxruntime` (1.31.0) não tinham wheels `cp315` no PyPI. Sem eles, `sentence-transformers[onnx]` não resolve.
- **O que o resto já aceita:** os 385 testes passam em 3.15 com as dependências disponíveis e o `secrets-resolver` pinado.
- **Quando desbloquear, fazer tudo de uma vez:** trocar `requires-python` para `>=3.15` (ou manter `>=3.11`, decidir); recriar o `.venv` em 3.15; regenerar o `uv.lock` (ele não tem `secrets-resolver`, que hoje vem da tag git); rodar a suíte completa, incluindo `test_embeddings_rank` e o código de embeddings, que não rodam sem torch; atualizar a menção de versão no README e no PROGRESS.
- **Checar:** `uv pip compile` com `--python-version 3.15` para torch e onnxruntime.

### 2. Qualidade das âncoras de links (implementado, não validado com o modelo real)
- **Estado:** commit `cff6fc5`. O LLM escolhe as âncoras a partir das keywords (link profile) do post alvo. O casamento pelo slug e as listas de stopwords foram removidos.
- **Decisões a confirmar:**
  - Candidatos **sem link profile são pulados**. Hoje são 18 posts pt e 3 en (ver item 4).
  - **Não há mais fallback pelo slug**. Se o LLM não devolver âncora, o candidato não gera link.
- **Para validar:** rodar `o` em alguns posts reais e comparar com as âncoras anteriores. Modelos de raciocínio tendem a falhar na exigência de texto verbatim (o README recomenda modelos de instrução).

### 3. Atalhos do Helix
- **Pendente (decisão do usuário):** os atalhos sugeridos no Helix ("jk" para sair do insert, mapeamento para salvar). O usuário quer ver depois.
- **Não queridos:** números de linha relativos.

### 4. Perfis de link faltando
- **18 posts pt** e **3 posts en** não têm link profile e, portanto, não têm keywords nem entram como candidatos.
- **Ação:** `hugin-profiles ~/projects/blogue-do-janio/content/pt/post` (e `content/en/post`), depois abrir o Hugin para preencher as keywords.
- **Atenção:** `hugin-profiles` ignora drafts por padrão (`--drafts` inclui). Posts recém-criados ficam sem perfil até serem publicados ou gerados com `o`.

### 5. Decisões sobre rascunhos
- **Decidido:** manter o comportamento atual. `hugin-profiles` ignora drafts; o perfil de um rascunho sai com `o`. O usuário confirmou.

### 6. Tradução para inglês (concluída, com exceções)
- **Feito:** comentários, docstrings, mensagens de CLI e de erro, e fixtures sem dependência de idioma (commit `c2765c6`).
- **Mantido de propósito:**
  - stopwords de PT/ES/EN em `normalizer.py` (dados de detecção de idioma);
  - `test_linker.py` e as linhas de acento de `test_normalizer.py` (testes de comportamento em português);
  - exemplos em português nos prompts de `llm.py` (linha 26, acentuação; linha ~316, exemplo de expressão composta);
  - palavras emprestadas como "café".
- **Decidir:** traduzir ou não os exemplos de prompt.

### 7. Generalização do código (auditoria feita, nada alterado)
Itens específicos do uso do autor encontrados no código:
- `engines.py`: `DEFAULT_ENGINES` com um endpoint local `localhost:5555` e o modelo `apple-ai`. Esse endpoint é do Apple Intelligence via Apfel, não do LM Studio.
- `linker.py` (`_is_affiliate_url`) e `affiliates.py` (exemplo `amzn.to`): afiliados só da Amazon; o atalho `z` insere link da Amazon.
- `hugo.py`: `DEFAULT_PERMALINK = "/:section/:slug/"` (o blog usa `/:slug/`); leitura de `.pages.yml` para categorias; mensagens que citam "PagesCMS" em `writer.py`, `drafting.py` e `draft_screens.py`.
- `redirects.py`: supõe `static/_redirects`. `git.py`: `SETTINGS_PATHS` supõe `hugin/config.toml` e `data/authors.toml`.
- `project.py`: `DEFAULT_AUTHOR_FIELD = "author"`.
- Testes: fixtures com exemplos de gatos (`cat food`, `litter box`, `arranhador`).
- **Decidir:** quais valores viram configuração e quais saem do código. Ver também a regra do `CLAUDE.md` sobre código em inglês.

### 8. Migração de keywords: limitações conhecidas
- Roda em **todo startup** sobre o diretório aberto. Posts sem o campo `keywords` e com perfil são preenchidos de novo, mesmo que o usuário tenha apagado o campo de propósito. Foi uma decisão do usuário.
- Só preenche se o repositório não tiver alterações em arquivos rastreados; caso contrário, avisa e não faz nada.
- Só lê posts de **um diretório por vez**. Os posts em inglês precisam de `hugin content/en/post`.
- `k` substitui as keywords atuais pelo perfil, sem perguntar.

### 9. Repositório do Jano (não é deste trabalho)
- Há três arquivos apagados sem commit em `.recall/` (`.capture.json`, `context.md`, `history.md`). Não foram tocados. Decidir se são do usuário e o que fazer com eles.
- As tags `v0.5.22`, `v0.5.23` e `v0.5.24` nunca foram criadas; só existem os commits de bump.

### 10. Itens migrados do beads (rascunhos por LLM e dependências)

O projeto deixou de usar o beads. Estes eram os itens abertos nele; o texto abaixo é o registro completo.

- **Rascunhos (`h`/`R`): conjunto de avaliação** (era `hugo-tagger-3a7`, P2, criado em 2026-10-10). Conjunto fixo de pedidos e um motor fixo para comparar as métricas de rascunho antes e depois de mudar o prompt. Adiado porque o usuário decidiu manter os prompts atuais por enquanto.
- **Rascunhos (`h`/`R`): detectar tiques de escrita de IA** (era `hugo-tagger-7a5`, P2, 2026-10-10). Medir no código travessões por mil palavras, o padrão "não X, é Y" e a proporção de frases curtas, e avisar no rascunho. Adiado pelo mesmo motivo.
- **Rascunhos (`h`/`R`): reduzir as amostras de escrita** (era `hugo-tagger-d34`, P2, 2026-10-10). Usar 2 a 3 posts, truncados, para caber no contexto de modelos fracos. Adiado pelo mesmo motivo.
- **Rascunhos (`h`/`R`): checar o tamanho dos rascunhos** (era `hugo-tagger-mi2`, P2, 2026-10-10). Para rascunhos novos, se a saída ficar abaixo de ~70% do alvo, pedir expansão uma vez. Adiado pelo mesmo motivo.
- **Rascunhos (`h`/`R`): simplificar o prompt de refatoração** (era `hugo-tagger-wtf`, P2, 2026-10-10). O prompt ainda está longo. Simplificar só se não trouxer de volta as falhas que ele corrige. Adiado pelo mesmo motivo.
- **Atualizar dependências travadas** (era `hugo-tagger-va3`, P4, criado em 2026-10-07, bloqueado). Estado: `transformers` 4.57.6, `sentence-transformers` 5.7.0, `huggingface-hub` 0.36.2, `tokenizers` 0.22.2 e `optimum` 2.1.0 estão travados (últimas versões: 5.19.0, 6.1.0, 2.1.1, 0.23.2 e 2.3.0). Causa: `optimum-onnx` 0.1.0 exige `optimum~=2.1.0` e `transformers<4.58`, e `src/hugin/embeddings.py` (linha ~176) usa `SentenceTransformer(backend='onnx')`, que depende dele. Opções: (1) esperar um `optimum-onnx` que suporte transformers 5, a opção segura; (2) trocar para `backend='torch'` e remover `optimum`, `optimum-onnx` e `onnx`, medindo antes tempo de carga, velocidade e memória; (3) usar onnxruntime direto, reescrita que não vale a pena. Também: o `uv.lock` está desatualizado porque o `secrets-resolver` deixou de ser pacote local (`../jano`) e hoje vem da tag git; `uv sync` e `uv lock` falham. Para recriar o ambiente, o registro antigo sugeria `uv venv --clear && uv pip install -e ../jano -e '.[dev]' --upgrade`, mas esse comando não reflete mais a dependência por tag: revisar antes de usar. Testar qualquer upgrade num venv separado primeiro.

### 11. Pesquisa web nos rascunhos (`h`/`R`, inspirada no Koala): implementada, falta validar o briefing em pautas reais
- **Estado:** implementada em 2026-11-11 (`src/hugin/research.py`, telas `ResearchScreen` e `BriefReviewScreen` em `tui/draft_screens.py`). Opção "Research the web first" no formulário de `h`/`R`: busca no Brave (5 resultados), leitura de até 3 páginas pelo próprio Hugin, briefing escrito pela engine (intenção de busca, tópicos, perguntas, lacunas, fatos com fonte, estrutura), revisão editável e envio ao escritor. Registro de cada pesquisa em `~/.hugin/research/<rascunho>.md`.
- **Chave:** no Jano em `brave.search`. Busca real testada em 2026-11-11: 5 resultados, 3 páginas lidas; páginas do Reddit não são legíveis sem JavaScript e ficam como "snippet only".
- **Para validar:** rodar em 3 a 5 pautas reais (pt e en) e avaliar: a consulta derivada pela engine é boa? As páginas lidas são úteis ou são lojas e agregadores? O briefing inventa fatos ou cita fontes inexistentes (a tela avisa)? O rascunho mantém a voz e linka as fontes? Ajustar `N_RESULTS`, `N_PAGES` e `PAGE_CHARS` conforme o resultado.
- **Primeiro teste real (2026-11-11, Amo Meu Gato, British Shorthair, `openai/gpt-5.6-terra`):** a reforma corrigiu fatos, mas cortou o que as fontes não citavam (HCM), perdeu 4 links internos e 1 afiliado, ficou defensiva e não identificou de qual fonte vinham alguns números. Corrigido no mesmo dia: na reforma o que as fontes não contradizem fica; cada fato diz de qual fonte vem; ressalva genérica no máximo uma vez; a seção "Gaps" do briefing pede fatos ausentes, não ressalvas; a reforma herda `image` (e outros campos de capa); uma conferência por texto lista imagens, links e tamanho perdidos e pergunta antes de salvar. Rodar de novo o mesmo post para comparar.
- **Lista de afirmações na reforma (implementada em 2026-11-11):** no `R`, a opção vira "Fact-check the original on the web first" (`src/hugin/factcheck.py`, telas `FactCheckScreen` e `ClaimsReviewScreen`). Teste real no original do British Shorthair, sem escrever o rascunho: 12 afirmações, 34 fontes, 26 lidas, cerca de 55 s. A HCM ficou como "keep" citando a Cornell; preço, Churchill/Nelson, Gato de Cheshire e Tom & Jerry foram para "correct". **Falta:** rodar o `R` completo nesse post e comparar com a análise anterior. **Não coberto:** o pedido do `R` que acrescenta conteúdo novo (não é afirmação do original) não é pesquisado; para isso, hoje só no `h`. Alguns sites com proteção anti-bot (ex.: Catster) respondem 403 e ficam como "snippet only".
- **Revisão das afirmações virou opcional (2026-11-11):** a pedido do usuário, as decisões da checagem vão direto ao escritor; a tela de revisão só aparece com "Review the decisions before writing" marcado, ou quando a checagem falha. O briefing do `h` seguiu o mesmo caminho ("Review the brief before writing", desmarcado por padrão).
- **Verificação do rascunho antes de salvar (implementada em 2026-11-11, `src/hugin/verify.py`):** links externos que não vêm do original nem das fontes (sem LLM); afirmações sem apoio nas referências, contra decisões da checagem e atribuições erradas (segunda chamada à engine, só quando há referências). Teste real no rascunho antigo do British Shorthair contra o original, sem as fontes: apontou 2 afirmações novas (genética do "azul", comparação com braquicefálicos), mas não apontou os dados atribuídos à Husse e à Purina, cujos textos não estavam disponíveis. Ou seja, deixa passar coisas. Avaliar no próximo `R` completo, agora com as fontes no prompt. **Não coberto:** links internos inventados (URL de post que não existe).
- **Correção automática após a verificação (2026-11-21, `verify.check_and_fix`):** em vez de só listar, o Hugin corrige: links externos desconhecidos viram texto (sem LLM) e uma terceira chamada à engine reescreve cada trecho problemático a partir das referências (corrige, generaliza ou remove). A tela de checagem só aparece com o que sobrou, mostrando também o que já foi corrigido; as correções vão para o log em `~/.hugin/research/`. **Avaliar no uso real:** se a engine copia o trecho (`find`) fielmente (senão o problema fica em aberto) e se as remoções não deixam o texto truncado. Não há segunda verificação depois da correção.
- **Experiências inventadas (2026-11-21):** o redator imitava a voz dos exemplos e inventava vivências do autor ("depois de destruir minha caneta tinteiro…"), e a verificação ignorava "the author's own experience" de propósito. Agora o prompt do redator proíbe isso e a verificação tem o tipo `personal`, conferido contra o pedido (e o original, num refactor); posts novos sem pesquisa também passam por essa checagem (só ela). **Avaliar no uso real:** se a checagem não marca como inventada uma experiência que você contou no pedido com outras palavras.
- **Tags longas (resolvido em 2026-11-11):** tags com mais de 3 palavras agora são recusadas, não cortadas: as sugestões do `t` saem da lista com um aviso, e tags digitadas à mão ou renomeadas no gerenciador são barradas até serem encurtadas.
- **Não feito (escolhas abertas):** análise de posts existentes contra a concorrência sem reescrever; escolha do tipo de busca (News, Scholar); pontuação de cobertura de termos. A leitura de página é um extrator HTML simples, sem JavaScript: páginas que só renderizam no navegador viram "no readable text".

### 12. Marcadores de imagem `[img]` (implementado em 2026-11-22, falta validar no uso real)
- **O que faz:** o prompt "Draft · image placeholders" pede ao redator (`h`/`R`) marcadores `[img]descrição[/img]` em linha própria, descrição em inglês, terminando em "Aspect ratio 16:9.", no máximo um por seção. `I` lista os marcadores do post e Enter copia a descrição. O `g` pergunta antes de remover marcadores de posts publicados; recusar cancela o sync. Rascunhos (`draft: true`) ficam com os seus. Código (cercas e inline) é ignorado. Módulo: `src/hugin/placeholders.py`.
- **Avaliar:** quantos marcadores o modelo gera e se as descrições servem para o ChatGPT/Midjourney; se o Midjourney precisa de `--ar 16:9` em vez do texto.
- **Também pendente (imagens no Typora):** testar a colagem de imagem com `typora-copy-images-to` (o link deve sair `/wp-content/uploads/<post>/...`). No amo-meu-gato, o post da anemia tem link quebrado no commit `3095e14b` e alterações locais não commitadas; a imagem `static/wp-content/uploads/anemia/Winged-Minimessenger-Chat-Bubble.png` está órfã. Decisão do usuário.

### 13. Números e estatísticas inventados (implementado em 2026-11-22, falta validar num `R` real)
- **Regra única:** detalhe preciso (estatística, porcentagem, contagem, data, recorde, estudo, citação) só com referência; o original de um refactor não conta. Sem referência, o ponto fica geral ou sai.
- **Onde:** prompt novo "Draft · precise figures" no redator; UNCONFIRMED da checagem perde o número; tipo `figure` na verificação, também no `h` sem pesquisa; `verify.unsourced_numbers` (sem LLM) aponta à verificação as frases com números ausentes das referências (decisões UNCONFIRMED/REMOVE não contam).
- **Avaliar:** num `R` de post antigo cheio de números, se sobra número sem fonte e se o texto não fica genérico demais; se números inofensivos (lista, anedota) são mantidos.

### 14. Check-list editorial do Amo Meu Gato (implementado em 2026-11-23, falta configurar e validar)
- **Feito:** regras nos prompts (título/descrição sem clickbait, resposta no início, sem enchimento, "estudos mostram" proibido, informação datada, opinião marcada, saúde), checagens novas ("vague", "health"), links mantidos do original abertos e conferidos, fontes confiáveis/excluídas, imagens (largura e alt no `g`), "Already on the blog?" no `h`, `keep_url`, `lastmod` só com mudança real, links nunca para posts substituídos, fusão de posts.
- **Falta configurar no Amo Meu Gato (`,`):** marcar "keep the original's address and date"; preencher as fontes confiáveis (cornell.edu, icatcare.org, catvets.com, wsava.org, cfmv.gov.br…); largura mínima 1200; `redacao-amg` como primeiro autor; regras editoriais do blog.
- **Não dá pelo Hugin:** garantir que a imagem gerada bate com a raça (só revisão humana); IPTC `DigitalSourceType` (o Hugin não converte nem grava imagens: isso cabe à ferramenta de imagens); "marcado para remover" (não existe essa marca; hoje só refactor/merge marcam um post como substituído).
- **Tamanho é guia (2026-11-23):** o tamanho pedido no `h` e o do original no `R` são referência, não meta. Só um refactor abaixo de 60% do original (ou uma fusão abaixo de 60% do post mais longo) gera aviso de possível perda de conteúdo.

### 15. Sincronização automática desligada (temporário, desde 2026-11-24)
- **Estado:** durante a grande refatoração do Amo Meu Gato, o Hugin só mexe no repositório do blog com o `g`. Saíram as duas sincronizações do início (`cli.py`: commit, pull e push ao abrir e depois das migrações) e o commit com push ao salvar as configurações do projeto (`save_and_sync` em `tui/project_settings.py` agora só grava o arquivo; as configurações vão no próximo `g`).
- **Continua igual:** a migração de keywords pode fazer um commit local (sem push), mas só roda com a árvore limpa, então não age enquanto houver posts alterados.
- **Para desfazer quando a refatoração terminar:** `git revert` do commit "Touch the blog repository only on 'g'". `commit_settings` e seus testes continuam em `git.py`, então o revert volta tudo como estava.

### 16. `[img]` em post publicado bloqueia o `g` (implementado em 2026-11-24; exceções a pensar)
- **Estado:** antes de qualquer outro passo do `g`, o Hugin procura `[img]` (sem diferenciar maiúsculas, inclusive dentro de código) em todo post que não é rascunho. Se achar, cancela a sincronização sem editar nada e mostra até 5 títulos, com "These and N more block the push.". Saiu a opção antiga de remover os marcadores automaticamente.
- **Falta decidir:** como liberar posts que mostram `[img]` de propósito (por exemplo, um tutorial de shortcodes). Hoje eles também bloqueiam.

### 17. `hugin-resize`: variantes `-480w`/`-800w` das imagens (implementado em 2026-11-26; falta a primeira rodada real)
- **Estado:** comando separado (`hugin-resize [SITE] [--dry-run] [--jobs N]`), fora do fluxo da TUI. Lê as larguras de `config/_default/params.toml` (`[imageProcessing.content] widths`), cria `nome-<W>w.ext` ao lado de cada imagem de `static/`, no mesmo formato, com `magick`. Não amplia imagens e não toca variantes que já existem. O `g` já as inclui no commit (`git add -A`).
- **Dry-run no Amo Meu Gato:** 2429 imagens, 4609 variantes a criar, 249 puladas por serem estreitas demais.
- **Falta:** rodar de verdade e conferir o tamanho final do repositório. O tema supõe que o original tem 1440w no `srcset`; para imagens menores isso fica impreciso.
- **Imagens novas (2026-11-26):** na volta do Typora (depois de `take()`) e no `g` (posts que vão no commit), o Hugin converte PNG/JPG/TIFF/HEIC dos posts para AVIF ou WebP, o que ficar menor, em cada tamanho: original, 800w e 480w. Troca os links em todos os posts que usam a imagem (traduções incluídas) e manda o original para `~/.hugin/trash`. AVIF/WebP/GIF ganham só as variantes que faltam. Código em `optimize.py`. Nomes sem URL encoding (regra do kpar, `images.slug()`): minúsculas, sem acentos, símbolos viram hífen; vale para PNG convertido, AVIF/WebP/GIF com nome ruim (renomeados com as variantes) e imagens trazidas do inbox. Limitação antiga: link Markdown com parênteses no nome do arquivo não é reconhecido. Teto fixo de 1200px (`optimize.MAX_WIDTH`, como no kpar): imagem mais larga é reduzida antes de tudo; o `hugin-resize` não aplica o teto às imagens antigas. **Tema:** o `header.html` declara o original como `1440w` no `srcset`; para imagens novas (1200px) isso fica errado — usar a largura real ou `1200w`. Falta validar num post real.
- **Ambiente:** `uv sync` falha porque `requires-python = ">=3.11"` e o `secrets-resolver` exige ≥3.12. Contorno: `uv pip install -e . --no-deps`. Correção provável: subir `requires-python` para `>=3.12`.

### 18. `lastmod` no futuro bloqueia o `g` (implementado em 2026-11-27; falta validar no uso real)
- **Estado:** logo depois da checagem de `[img]`, e antes de editar qualquer arquivo, o `g` procura posts publicados com `lastmod` (ou `modified`, sem diferenciar maiúsculas) posterior ao momento atual. Front matter YAML e TOML. Se achar, cancela a sincronização e mostra até 5 posts, com a data de cada um. Código em `src/hugin/future_lastmod.py`.
- **Regras de comparação:** data com fuso é comparada como instante; data sem fuso é tratada como hora local; um dia sem hora (`2026-11-27`) vale meia-noite, então hoje nunca conta como futuro. Rascunhos podem ter qualquer data.
- **Fora do escopo:** `date`/`publishDate` no futuro não bloqueiam, porque é assim que o Hugo agenda posts.
- **Post agendado (2026-12-02, commit `210de24`; falta validar no uso real):** um `lastmod` no futuro não bloqueia se não passar da data de publicação do post. Além disso, o `g` agora corrige todo post publicado (YAML) cujo `lastmod` seja anterior à data de publicação: o `lastmod` passa a ser essa data, e uma notificação diz quantos posts mudaram. A data de publicação segue a ordem do Hugo: `publishDate`, `pubdate`, `published`, `date`. Só a linha do `lastmod` é reescrita. Drafts, TOML e posts sem uma das duas datas ficam como estão. Código em `future_lastmod.raise_to_publication`, chamado em `action_git_sync` depois da remoção dos campos de rascunho.
- **Agendados na lista (2026-12-02, commit `f9551b6`; falta validar no uso real):** posts com `draft: false` e data de publicação no futuro aparecem com o título em ciano na lista. A data segue a mesma ordem do Hugo (`publishDate`, `pubdate`, `published`, `date`). Código em `future_lastmod.is_scheduled`, usado em `_row_cells` de `review.py`. A cor é calculada quando a linha é desenhada: um post cuja data já passou só deixa de ficar ciano quando a lista é recarregada.
- **Edição pelo Hugin grava o relógio:** qualquer edição salva no editor interno (`e`, estruturado ou Raw) ou no externo (`E`) põe `lastmod` na hora do computador, mesmo que só o front matter tenha mudado. Salvar ou fechar sem mudar nada não mexe no campo. No Raw e no externo, só a linha do `lastmod` muda (`writer.stamp_lastmod`), e o resto fica como foi escrito.
- **Editor (`e`):** `lastmod` aparece só para leitura, na linha do `date`.

## Projeto separado (a tratar em outra sessão)

- **Amo Meu Gato:** projeto diferente, a ser tratado em sessão própria. Nada deste arquivo se aplica a ele. Ao retomar, informar o repositório e o contexto do projeto antes de qualquer mudança.

## Estado do git ao salvar este arquivo

- `hugo-tagger`: `main` sincronizado com `origin` (último commit de código `f9551b6`, `lastmod` nunca anterior à publicação). A pasta `.beads/` foi removida do repositório e do disco.
- Este arquivo (`PENDENCIAS.md`) está commitado.
