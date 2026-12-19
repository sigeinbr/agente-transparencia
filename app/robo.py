"""Robô que encontra o site do órgão, entra no portal da transparência e navega
pelos menus como uma pessoa, anotando quantos cliques leva até cada informação.
"""
import collections
import heapq
import json
import re
import time
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from avaliacao import carregar_criterios, norm

CONFIG = {
    "max_paginas": 220,          # páginas abertas no máximo por avaliação
    "max_paginas_site": 45,
    "max_paginas_tabela": 6,     # páginas de tabela varridas para achar os exercícios anteriores      # dessas, no máximo quantas fora do portal (site institucional)
    "max_profundidade": 4,       # cliques a partir da página inicial do site
    "tempo_max_seg": 1500,       # 20 minutos no máximo
    "espera_ms": 1500,           # espera depois de abrir cada página (portais em Angular demoram)
    "timeout_ms": 25000,
    "args_navegador": [],        # parâmetros extras do Chromium (uso em testes)
    "navegadores": ["msedge", "chrome", None],  # ordem de preferência (None = navegador interno do Playwright)
}

EXT_DOCS = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".ods", ".odt", ".zip", ".rar", ".txt", ".xml", ".json")
HOSTS_IGNORADOS = ("facebook.", "instagram.", "youtube.", "youtu.be", "twitter.", "x.com", "wikipedia.", "linkedin.",
                   "google.", "tiktok.", "whatsapp.", "jusbrasil.", "ibge.gov.br", "tce", "tcm", "cidade-brasil",
                   "bing.", "duckduckgo.", "gov.br/pt-br", "mapas.", "waze.", "tripadvisor.")
TERMOS_NAVEGACAO = ["transparencia", "acesso a informacao", "contas publicas", "financ", "orcament",
                    "gestao", "prestacao", "publicac", "documentos", "relatorios", "institucional", "servicos",
                    "consultas", "planejamento", "administracao", "ouvidoria", "legislativo", "previdencia", "atendimento"]

# critérios de atendimento, serviços e legislação que o PNTP aceita em plataformas próprias do órgão fora do portal
EXTERNOS_SERVICOS = {"2.6", "11.8", "11.9", "11.10", "12.1", "12.2", "12.3", "12.4", "12.5", "12.6", "14.1", "14.2", "14.3",
                     "15.1", "15.2", "15.3", "15.4", "16.1", "18.1", "18.2", "18.3", "18.4", "18.5", "18.6",
                     "19.1", "19.2", "19.3", "19.4", "6.6", "6.7", "2.8", "20.2", "20.3", "20.9"}

JS_ABAS = r"""
async () => {
  const fora = e => e.closest('header,nav,footer,[role=banner],[role=navigation],.menu,[class*=menu-principal],[class*=navbar],[class*=cookie],[id*=cookie]');
  const ruim = /imprimir|exportar|baixar|download|pdf|excel|csv|xls|compartilh|fechar|login|entrar|sair|acessibilidade|contraste|fonte|^a ?[+-]$|^[+-]$|libras|whatsapp|facebook|instagram|youtube|anterior|pr[oó]xim|^\d+$|limpar|pesquis|buscar|filtr|cookie|aceitar|rejeitar|concordo|atualizar|enviar|salvar|voltar|ouvir|menu/i;
  const cands = [...document.querySelectorAll('[role=tab],[data-toggle=tab],[data-toggle=pill],[data-bs-toggle=tab],[data-bs-toggle=pill],.nav-tabs a,.nav-pills a,.tabs a,.tab a,a[href="javascript:;"],a[href="javascript:void(0)"],a[href="javascript:void(0);"],a[href="#"],button:not([type=submit])')]
    .filter(e => { const t = (e.innerText || e.textContent || '').replace(/\s+/g, ' ').trim();
                   return t && t.length <= 60 && !ruim.test(t) && !fora(e) && (e.offsetWidth || e.offsetHeight); });
  const vistos = new Set(); const textos = [];
  const principal = document.querySelector('main,#conteudo,[role=main]') || document.body;
  const antes = principal.innerText; let n = 0;
  for (const e of cands) {
    const t = (e.innerText || e.textContent).replace(/\s+/g, ' ').trim();
    if (vistos.has(t)) continue; vistos.add(t);
    if (++n > 6) break;
    const url = location.href;
    try { e.click(); } catch (x) { continue; }
    await new Promise(r => setTimeout(r, 700));
    if (location.href !== url) break;
    const agora = principal.innerText;
    if (agora !== antes) textos.push('[aba ' + t + '] ' + agora.slice(0, 5000));
  }
  return {abas: [...vistos].slice(0, 6), texto: textos.join(' \n ').slice(0, 20000)};
}
"""

JS_COLUNAS = r"""
() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const t = Array.from(document.querySelectorAll('th, [role=columnheader]')).filter(vis)
    .map(e => (e.innerText || '').replace(/\s+/g, ' ').trim()).filter(x => x && x.length < 80);
  return Array.from(new Set(t)).slice(0, 80);
}
"""

JS_TABELA = r"""
() => {
  // a maior tabela visível: cabeçalhos e as primeiras linhas (texto de cada célula)
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const limpa = e => (e.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120);
  let melhor = null, n = 0;
  for (const t of document.querySelectorAll('table')) {
    if (!vis(t)) continue;
    const q = t.querySelectorAll('tbody tr').length || t.querySelectorAll('tr').length;
    if (q > n) { n = q; melhor = t; }
  }
  if (!melhor) return null;
  const cab = Array.from(melhor.querySelectorAll('thead th, thead td')).map(limpa);
  const trs = Array.from(melhor.querySelectorAll('tbody tr')).filter(vis).slice(0, 50);
  const linhas = trs.map(tr => Array.from(tr.querySelectorAll('td')).map(limpa)).filter(l => l.length > 1);
  return {cabecalho: cab, linhas: linhas};
}
"""

JS_COLETA = r"""
() => {
  const txt = el => ((el.innerText || '').trim() || (el.textContent || '').trim() || el.getAttribute('title') || el.getAttribute('aria-label')
                     || ((el.querySelector && el.querySelector('img')) ? (el.querySelector('img').getAttribute('alt') || el.querySelector('img').getAttribute('title') || '') : '')
                     || '').replace(/\s+/g, ' ').trim();
  const menuDe = a => {  // rótulo do menu suspenso onde o link está (ex.: TRANSPARÊNCIA)
    const li = a.parentElement && a.parentElement.closest('li');
    const pai = li && li.parentElement && li.parentElement.closest('li');
    const primeiro = pai && pai.querySelector('a');
    return primeiro && primeiro !== a ? txt(primeiro).slice(0, 60) : '';
  };
  // menus que navegam por script guardam o endereço fora do href (href="javascript:void(0)"): em data-x (base64,
  // comum em sites de prefeituras), data-href, data-url ou data-link
  const oculto = a => {
    for (const nome of ['data-x', 'data-href', 'data-url', 'data-link']) {
      let v = (a.getAttribute(nome) || '').trim();
      if (!v) continue;
      if (!/^https?:\/\//i.test(v)) { try { v = atob(v).trim(); } catch (e) { continue; } }
      if (/^https?:\/\/[^\s"'<>]+$/i.test(v)) return v;
    }
    return '';
  };
  const links = [...document.querySelectorAll('a[href]')].slice(0, 800).map(a => {
    const r = a.getBoundingClientRect();
    let href = a.href;
    if (typeof href !== 'string') { try { href = new URL(a.getAttribute('href') || '', location.href).href; } catch (e) { href = ''; } }
    if (!/^https?:/i.test(href || '')) href = oculto(a) || href;
    return {href: href, texto: txt(a).slice(0, 160), menu: menuDe(a), visivel: !!(a.offsetWidth || a.offsetHeight || a.getClientRects().length),
            y: Math.round(r.top + window.scrollY)};
  });
  const heads = [...document.querySelectorAll('h1,h2,h3,.breadcrumb,[aria-label*=breadcrumb i]')].slice(0, 4).map(txt).join(' | ').slice(0, 600);
  const campos = [...document.querySelectorAll('input[type=text],input[type=date],input[type=number],input:not([type]),select')]
                   .filter(e => (e.offsetWidth || e.offsetHeight) && !e.closest('header,nav,footer,[role=banner],[role=navigation]')).length;
  const opcoes = [...document.querySelectorAll('select option, mat-option, li[role=option]')].map(o => o.textContent.trim()).join(' ').slice(0, 6000);
  const botoes = [...document.querySelectorAll('button,a,[role=button],[title],[aria-label]')].slice(0, 1500)
                   .map(e => txt(e) + ' ' + (e.getAttribute('title') || '') + ' ' + (e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('href') || ''))
                   .join(' ').slice(0, 30000);
  const corpo = (document.body ? document.body.innerText : '').slice(0, 80000);
  const principal = document.querySelector('main,#conteudo,[role=main]') || document.body;
  const secoes = [...principal.querySelectorAll('h2,h3')].slice(0, 60).map((h, i) => {
    let t = '', n = h.nextElementSibling, k = 0;
    while (n && k < 15 && !/^H[1-3]$/.test(n.tagName)) { t += ' ' + (n.innerText || n.textContent || ''); n = n.nextElementSibling; k++; }
    if (!t.trim()) {
      const s = h.closest('section,article');
      if (s && s !== principal) t = (s.innerText || s.textContent || '').replace(h.innerText || '', '');
    }
    const ancora = h.id || (h.closest('section[id],article[id],div[id]') || {}).id || ('secao-' + i);
    return {titulo: txt(h).slice(0, 140), ancora, texto: t.replace(/\s+/g, ' ').trim().slice(0, 5000)};
  }).filter(s => s.titulo && s.texto);
  const h = document.documentElement.outerHTML.toLowerCase();
  return {
    titulo: document.title || '', heads, links, campos, opcoes, botoes, corpo, secoes,
    // só conta como 'exige login' quando o campo de senha está visível e a página quase não tem conteúdo
    senha: [...document.querySelectorAll('input[type=password]')].some(e => e.offsetWidth || e.offsetHeight)
           && (document.body ? document.body.innerText.length : 0) < 2500,
    busca: !!document.querySelector('input[name=s],input[name=q],input[name*=search i],[aria-label*=buscar i],[aria-label*=pesquisar i],[title*=pesquisar i],[title*=buscar i],a[href*="?s="],a[href*="/busca"],a[href*="/pesquisa"],input[type=search],input[name*=busca i],input[name*=pesq i],input[placeholder*=pesquis i],input[placeholder*=busc i],input[aria-label*=pesquis i],input[aria-label*=busca i],[class*=search i] input,[id*=search i] input,[class*=busca i] input'),
    vlibras: h.includes('vlibras'),
    contraste: /contrast/.test(h),
    // widgets de acessibilidade que montam os botões (contraste, tamanho do texto) só quando abertos: o código da
    // página traz apenas o script deles (UserWay, EqualWeb, accessiBe, One Click Accessibility, WP Accessibility...)
    widget_acess: /userway|equalweb|acsbapp|accessibe|pojo-a11y|a11y-toolbar|wpa-toolbar|accessibility-widget|acessibilidade-widget|widget-acessibilidade/.test(h),
    fonte_html: /(aumentar|diminuir)[-_ ]?(a[-_ ]?|o[-_ ]?)?(fonte|texto|letra)|font[-_]?(size|increase|decrease|plus|minus|maior|menor|up|down)|(increase|decrease)[-_]?font|tamanho[-_]?(da[-_]?|do[-_]?)?(fonte|texto)/.test(h),
    mapa_html: /mapa[-_ ]do[-_ ]site|sitemap|mapa-site/.test(h),
    breadcrumb: h.includes('breadcrumb') || /voc[eê] est[aá] aqui/i.test(document.body ? document.body.innerText : ''),
  };
}
"""

JS_FILTRO_BETHA = r"""
async (precisa) => {
  const esperar = ms => new Promise(r => setTimeout(r, ms));
  const b = document.querySelector('button.filtro-button');
  if (!b) return null;
  b.click();
  await esperar(1800);
  let anos = [...document.querySelectorAll('label[for*="-term-"]')]
    .filter(l => /^(ano|exerc)/i.test(l.getAttribute('for') || ''))
    .map(l => (l.innerText || '').trim());
  b.click();
  await esperar(500);
  return anos;
}
"""

JS_MENU_BETHA = r"""
async () => {
  // Portal padrão da Betha: os itens do menu não têm endereço (navegam por clique).
  // Clica em cada um, anota para onde foi e volta para a página inicial do portal.
  // Itens que só abrem um submenu (ex.: #menu-cards) têm os subitens clicados também.
  const esperar = ms => new Promise(r => setTimeout(r, ms));
  const inicio = location.href;
  const rota = h => /#\/[^\/?]+\/.+/.test(h);
  const txt = a => (a.textContent || '').replace(/\s+/g, ' ').trim();
  const itens = () => [...document.querySelectorAll('a:not([href])')].filter(a => txt(a) && txt(a).length < 90 && !/^ir para/i.test(txt(a)));
  const fila = [...new Set(itens().map(txt))].map(t => [t]);
  const conhecidos = new Set(fila.map(c => c[0]));
  const vistos = {}, res = [];
  const minimo = Math.max(1, Math.floor(fila.length / 2));
  const voltar = async () => {
    if (location.href === inicio) return;
    location.href = inicio;
    for (let k = 0; k < 24 && itens().length < minimo; k++) await esperar(200);
    await esperar(150);
  };
  const clicar = async t => {
    const el = itens().find(a => txt(a) === t);
    if (!el) return false;
    try { el.click(); } catch (e) { return false; }
    for (let k = 0; k < 8 && !rota(location.href); k++) await esperar(250);
    await esperar(400);
    return true;
  };
  for (let i = 0; i < fila.length && i < 220; i++) {
    const caminho = fila[i];
    await voltar();
    let ok = true;
    for (const t of caminho) { if (!(await clicar(t))) { ok = false; break; } if (rota(location.href)) break; }
    if (!ok) continue;
    if (rota(location.href)) {
      if (!vistos[location.href]) {
        vistos[location.href] = 1;
        res.push({href: location.href, texto: caminho[caminho.length - 1], menu: 'menu do portal', visivel: true, y: 0});
      }
    } else if (caminho.length < 3) {
      // abriu um submenu na mesma página: enfileira os subitens novos
      for (const t of [...new Set(itens().map(txt))]) {
        if (!conhecidos.has(t)) { conhecidos.add(t); fila.push(caminho.concat([t])); }
      }
    }
  }
  if (location.href !== inicio) location.href = inicio;
  return res;
}
"""

JS_ABRE_MENU_TRANSPARENCIA = r"""
() => {
  const a = [...document.querySelectorAll('a,button')].find(e => /transpar[eê]ncia/i.test(e.textContent || '')
      && (!e.getAttribute('href') || /^(javascript:|#$)/.test(e.getAttribute('href'))));
  if (!a) return false;
  a.click();
  return true;
}
"""

JS_MAIS_LINHAS = r"""
() => {
  // seleciona a maior opção de "registros por página" (ex.: 20 / 50 / 100)
  const sel = [...document.querySelectorAll('select')].find(s => s.options.length && [...s.options].every(o => /^\s*\d+\s*$/.test(o.text)));
  if (!sel) return false;
  const maior = [...sel.options].reduce((a, o) => (+o.text > +a.text ? o : a));
  if (sel.value === maior.value) return false;
  sel.value = maior.value;
  sel.dispatchEvent(new Event('change', {bubbles: true}));
  return true;
}
"""

JS_PROXIMA_PAGINA = r"""
() => {
  // botão "próxima página" da tabela (sem usar a busca)
  const cands = [...document.querySelectorAll('a, button, li')].filter(e => {
    const t = (e.innerText || '').trim(), r = ((e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('title') || '')).toLowerCase();
    return (/pr[oó]xim|next/.test(r) || /^(›|»|>|pr[oó]xima)$/i.test(t))
      && !e.disabled && !/disabled/.test(e.className) && !(e.closest('li') && /disabled/.test(e.closest('li').className))
      && (e.offsetWidth || e.offsetHeight);
  });
  if (!cands.length) return false;
  cands[cands.length - 1].click();
  return true;
}
"""

RE_ATUALIZACAO = re.compile(r"atualiza\w*[^0-9\n]{0,40}?(\d{1,2})/(\d{1,2})/(\d{4})")
RE_DATA = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
RE_ANO = re.compile(r"\b(20[0-3]\d)\b")
RE_EXPORTA = re.compile(r"(?<![a-z])(csv|xlsx?|ods|json|xml|txt|planilha|exportar dados|dados abertos)(?![a-z])")



def _pypdf():
    """Leitor de PDF; instala sozinho na primeira vez, se faltar."""
    try:
        import pypdf
        return pypdf
    except ImportError:
        pass
    try:
        import subprocess
        import sys
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pypdf"], timeout=180, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        import pypdf
        return pypdf
    except Exception:
        return None


def resumo_tabela(tab):
    """Resumo da maior tabela da página: quantas linhas foram lidas, anos citados nelas e o preenchimento de cada coluna."""
    cab = [norm(c) for c in tab.get("cabecalho") or []]
    linhas = tab.get("linhas") or []
    largura = max(len(l) for l in linhas)
    if len(cab) != largura:
        cab = (cab + ["coluna %d" % (i + 1) for i in range(len(cab), largura)])[:largura]
    preench = {}
    for i, nome in enumerate(cab):
        valores = [l[i] for l in linhas if i < len(l)]
        cheios = [v for v in valores if v and v.strip() not in ("-", "--", "0", "0,00", "R$ 0,00", "n/a", "N/A")]
        preench[nome] = round(len(cheios) / len(linhas), 2) if linhas else 0.0
    anos = sorted({int(a) for l in linhas for a in RE_ANO.findall(" ".join(l))})
    return {"linhas_lidas": len(linhas), "anos": anos, "preenchimento": preench}


def texto_pdf(dados, max_paginas=4):
    pypdf = _pypdf()
    if not pypdf:
        return None
    import io
    leitor = pypdf.PdfReader(io.BytesIO(dados))
    paginas = list(leitor.pages)
    escolhidas = paginas[:max_paginas] + (paginas[-1:] if len(paginas) > max_paginas else [])
    return " ".join((p.extract_text() or "") for p in escolhidas)[:20000]

def slug(nome, sep=""):
    return re.sub(r"[^a-z0-9]+", sep, norm(nome)).strip("-")


def host(url):
    try:
        return urlparse(url).netloc.lower().replace("www.", "")
    except Exception:
        return ""


def raiz(url):
    """Raiz do portal: domínio + identificador do órgão nas plataformas que atendem vários órgãos no mesmo endereço.
    Ex.: transparencia.betha.cloud#<código>, portal.cr2.co?entidade=placas, transparencia.tetratecnologia.com/pa/placas"""
    try:
        u = urlparse(url)
    except Exception:
        return ""
    h = u.netloc.lower().replace("www.", "")
    frag, path, query = u.fragment, u.path.lower(), parse_qs(u.query)
    if "betha" in h:
        # código do órgão no portal Betha (ex.: #/pEAECnf5YJUCZD5uZeS-Qw==); o retorno do login (#access_token=...)
        # e a página genérica (#/) não identificam órgão nenhum
        m = re.match(r"/?([A-Za-z0-9_+-]{8,}={0,2})(?:[/?]|$)", frag or "")
        return h + "#" + m.group(1) if m else h
    if "entidade" in query:
        return h + "?entidade=" + norm(query["entidade"][0])
    m = re.search(r"/entidade/([^/?#]+)", path)
    if m:
        return h + "/entidade/" + m.group(1)
    if "tetratecnologia" in h:
        partes = [p for p in path.split("/") if p]
        return h + "/" + "/".join(partes[:2]) if len(partes) >= 2 else h
    return h


def portal_de_outra_esfera(url):
    """Portal da transparência do estado ou da União (ex.: transparencia.mg.gov.br, portaldatransparencia.gov.br):
    não é o portal do órgão avaliado, mesmo quando o site do órgão tem link para ele."""
    return bool(re.match(r"^(transparencia|portaldatransparencia|portaltransparencia)\.([a-z]{2}\.)?gov\.br$", host(url)))


def dominio_principal(h):
    """Domínio do órgão sem subdomínios de serviço (legislacao.pmna.ms.gov.br -> pmna.ms.gov.br)."""
    partes = h.split(".")
    for i in range(len(partes)):
        resto = ".".join(partes[i:])
        if re.match(r"^[^.]+\.[a-z]{2}\.(gov|leg)\.br$", resto) or re.match(r"^[^.]+\.(gov|leg|com|org|net)\.br$", resto):
            return resto
    return h


def canon(url):
    u = url.strip()
    u = re.sub(r"^http://", "https://", u)
    if "#" in u and not re.search(r"#[/!]", u):
        u = u.split("#", 1)[0]  # âncoras simples (#, #topo) são a mesma página
    if u.endswith("/"):
        u = u[:-1]
    return u.lower()


def eh_documento(url):
    caminho = urlparse(url).path.lower()
    return caminho.endswith(EXT_DOCS)


class Aba:
    """Aba do navegador que pode ser trocada por uma nova se travar ("Page crashed": falta de memória em sites
    pesados). Repassa tudo para a página do Playwright; quem usa a aba não precisa saber da troca."""

    def __init__(self, ctx):
        self._ctx = ctx
        self._pagina = ctx.new_page()
        self._travou = False
        self._pagina.on("crash", lambda *_: setattr(self, "_travou", True))

    def travou(self):
        return self._travou or self._pagina.is_closed()

    def marcar_travada(self):
        self._travou = True

    def viva(self):
        """Confere se a aba ainda responde (o aviso de travamento pode chegar depois do erro)."""
        if self.travou():
            return False
        try:
            self._pagina.wait_for_timeout(300)  # dá tempo de chegar o aviso de travamento
        except Exception:
            self._travou = True
        return not self.travou()

    def renovar(self):
        try:
            self._pagina.close()
        except Exception:
            pass
        self._pagina = self._ctx.new_page()
        self._travou = False
        self._pagina.on("crash", lambda *_: setattr(self, "_travou", True))

    def __getattr__(self, nome):
        return getattr(self._pagina, nome)


class Robo:
    def __init__(self, cidade, uf, poder, site_informado=None, mostrar=False, log=print):
        self.cidade, self.uf, self.poder = cidade.strip(), uf.strip().upper(), poder
        self.site_informado = (site_informado or "").strip()
        self.mostrar = mostrar
        self.historico = []

        def registrar(msg):
            self.historico.append(time.strftime("%H:%M:%S ") + str(msg))
            log(msg)

        self.log = registrar
        self.inicio = time.time()
        self.paginas_abas = 0
        criterios, _ = carregar_criterios(poder)
        termos = set(TERMOS_NAVEGACAO)
        for c in criterios:
            termos.update(norm(p) for p in c.get("palavras", []))
        self.termos = sorted(termos)

    # ------------------------------------------------------------ navegador
    def abrir(self, page, url, _de_novo=False):
        if isinstance(page, Aba) and page.travou():
            try:
                page.renovar()
                self.log("  a aba do navegador tinha travado; abri uma nova")
            except Exception as erro:  # o navegador inteiro caiu: não há como abrir mais nada
                self.log("  não abriu %s (navegador fechado: %s)" % (url, (str(erro).splitlines() or [""])[0][:80]))
                return None
        t0 = time.time()
        try:
            try:
                resp = page.goto(url, timeout=CONFIG["timeout_ms"], wait_until="domcontentloaded")
            except Exception as erro:
                if "chrome-error" not in str(erro) and "interrupted" not in str(erro) and "ERR_CONNECTION" not in str(erro):
                    raise
                self.log("  conexão interrompida em %s; tentando de novo..." % url)
                page.wait_for_timeout(2500)
                resp = page.goto(url, timeout=CONFIG["timeout_ms"], wait_until="commit")
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=CONFIG["timeout_ms"])
                except Exception:
                    pass
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(CONFIG["espera_ms"])
            if resp is not None and resp.status >= 400:
                self.log("  %s respondeu com erro %d" % (url, resp.status))
                return None
            if "betha" in page.url and "transparencia" in page.url:
                try:  # consultas da Betha carregam a tabela depois
                    padrao = r"/Registros encontrados|Nenhum registro|nenhum resultado/i" if "/consulta" in page.url else r"/Registros encontrados|atualiza/i"
                    page.wait_for_function("document.body && %s.test(document.body.innerText)" % padrao,
                                           timeout=12000 if "/consulta" in page.url else 8000)
                except Exception:
                    pass
            info = page.evaluate(JS_COLETA)
            try:  # cabeçalhos das tabelas: mostram se a consulta traz os campos que a pergunta do PNTP exige
                info["colunas"] = page.evaluate(JS_COLUNAS) or []
            except Exception:
                info["colunas"] = []
            try:  # conteúdo da maior tabela: linhas do ano atual e campos preenchidos
                info["tabela"] = page.evaluate(JS_TABELA)
            except Exception:
                info["tabela"] = None
            if len(info.get("links", [])) < 5 and "betha" not in page.url:
                # página ainda montando (sites lentos ou que reconectam): espera e lê de novo
                page.wait_for_timeout(5000)
                try:
                    page.wait_for_load_state("networkidle", timeout=8000)
                except Exception:
                    pass
                info = page.evaluate(JS_COLETA)
            info["anos_filtro"] = []
            info["abas_texto"] = ""

            if "betha" in page.url and "transparencia" in page.url and re.search(r"#/[^/?]+/?(\?.*)?$", page.url):
                try:
                    extras = page.evaluate(JS_MENU_BETHA) or []
                    if extras:
                        self.log("  menu do portal Betha: %d consultas encontradas clicando nos itens" % len(extras))
                        info["links"] = info["links"] + extras
                    # páginas fixas do portal Betha abertas por botões sem link (estatísticas do SIC, LGPD, FAQ)
                    base_b = page.url.split("?")[0].rstrip("/")
                    info["links"] = info["links"] + [
                        {"href": base_b + "/" + sub, "texto": txt_, "menu": "transparencia", "visivel": True, "y": 0}
                        for sub, txt_ in (("acesso-informacao/estatistica-acesso-informacao", "Estatísticas do acesso à informação"),
                                          ("lgpd", "LGPD e Governo Digital"), ("perguntas-frequentes", "Perguntas frequentes"))]
                except Exception as erro:
                    self.log("  não consegui ler o menu do portal Betha (%s)" % str(erro)[:80])
            if "betha" in page.url and "transparencia" in page.url:
                try:
                    info["anos_filtro"] = page.evaluate(JS_FILTRO_BETHA) or []
                    ano = int(time.strftime("%Y"))
                    precisa = [ano - 1, ano - 2, ano - 3]
                    na_tela = set(RE_ANO.findall(info["corpo"][:30000]))
                    sem_registros = re.search(r"registros encontrados:? ?0(?!\d)", norm(info["corpo"][:4000]))
                    if not info["anos_filtro"] and "registros encontrados" in norm(info["corpo"][:3000]) and not sem_registros \
                            and not all(str(a) in na_tela for a in precisa) and not getattr(self, "sem_varredura", False):
                        info["anos_filtro"] = [str(a) for a in self.anos_por_varredura(page, page.url, precisa)]
                except Exception:
                    pass
            # abas e botões que só mostram o conteúdo depois do clique (ex.: presenças e votações do vereador, encarregado da LGPD)
            caminho_pg = urlparse(page.url).path.strip("/")
            consulta_betha = "betha" in page.url and (re.search(r"/(consulta|consultas|agrupador|incorporacao)/", page.url)
                                                       or re.search(r"#/[^/?]+/?$", page.url))
            if not consulta_betha and (caminho_pg or "#/" in page.url) and self.paginas_abas < CONFIG.get("max_paginas_abas", 60):
                try:
                    url_antes = page.url
                    ab = page.evaluate(JS_ABAS) or {}
                    if ab.get("texto"):
                        info["abas_texto"] = ab["texto"]
                        self.paginas_abas += 1
                    if page.url != url_antes:
                        page.goto(url_antes, timeout=CONFIG["timeout_ms"], wait_until="domcontentloaded")
                except Exception:
                    pass
            info["url_final"] = page.url
            info["tempo"] = round(time.time() - t0, 1)
            return info
        except Exception as erro:
            if not _de_novo and isinstance(page, Aba) and (re.search(r"crash|detached|has been closed", str(erro), re.I) or not page.viva()):
                page.marcar_travada()
                self.log("  a aba do navegador travou em %s; tentando de novo numa aba nova" % url)
                return self.abrir(page, url, _de_novo=True)  # a troca da aba acontece no começo de abrir()
            self.log("  não abriu %s (%s)" % (url, (str(erro).splitlines() or [""])[0][:120]))
            return None

    def anos_por_varredura(self, page, url, precisa):
        """Consultas da Betha sem lista de anos no filtro (ex.: RGF, RREO): varre a própria tabela,
        com o maior número de linhas por página, passando as páginas e lendo os anos das linhas.
        Não digita nada na busca da consulta (a busca esconderia o resultado)."""
        achados = set()
        try:
            page.goto(url, timeout=CONFIG["timeout_ms"])
            page.reload(wait_until="domcontentloaded")
            for _ in range(3):  # a Betha passa por uma página de autenticação e volta
                try:
                    page.wait_for_function("document.body && /Registros encontrados/i.test(document.body.innerText)", timeout=8000)
                    break
                except Exception:
                    page.wait_for_timeout(1000)
            if page.evaluate(JS_MAIS_LINHAS):
                page.wait_for_timeout(2500)
            for _ in range(CONFIG["max_paginas_tabela"]):
                linhas = page.evaluate("[...document.querySelectorAll('table tbody tr')].map(t => t.innerText).join(' ')")
                achados |= {int(a) for a in RE_ANO.findall(linhas)}
                if all(a in achados for a in precisa):
                    break
                antes = page.evaluate("(document.querySelector('table tbody tr') || {}).innerText || ''")
                if not page.evaluate(JS_PROXIMA_PAGINA):
                    break
                for _ in range(20):  # espera a tabela trocar de página
                    page.wait_for_timeout(250)
                    if page.evaluate("(document.querySelector('table tbody tr') || {}).innerText || ''") != antes:
                        break
        except Exception as erro:
            self.log("  varredura da tabela interrompida (%s)" % str(erro)[:80])
        encontrados = [a for a in precisa if a in achados]
        self.log("  série histórica pela varredura da tabela: " + (", ".join(map(str, encontrados)) or "nenhum exercício anterior"))
        return encontrados

    # ------------------------------------------------------------ achar o site
    def candidatos_padrao(self):
        s, s2, uf = slug(self.cidade), slug(self.cidade, "-"), self.uf.lower()
        if self.poder == "executivo":
            bases = [f"{s}.{uf}.gov.br", f"{s2}.{uf}.gov.br", f"pm{s}.{uf}.gov.br", f"prefeitura{s}.{uf}.gov.br"]
        elif self.poder == "camara":
            bases = [f"{s}.{uf}.leg.br", f"{s2}.{uf}.leg.br", f"camara{s}.{uf}.gov.br", f"cm{s}.{uf}.gov.br",
                     f"cv{s}.{uf}.gov.br", f"camara{s}.{uf}.leg.br"]
        else:
            bases = []
        urls = []
        for b in bases:
            urls += [f"https://www.{b}", f"https://{b}"]
        for b in bases:
            urls += [f"http://www.{b}"]
        return urls

    def consulta_busca(self):
        if self.poder == "executivo":
            return f"prefeitura municipal de {self.cidade} {self.uf} site oficial"
        if self.poder == "camara":
            return f"câmara municipal de {self.cidade} {self.uf} vereadores"
        return f"instituto de previdência dos servidores municipais {self.cidade} {self.uf} RPPS"

    def buscar_na_web(self, page):
        consulta = quote_plus(self.consulta_busca())
        achados = []
        for url, seletor in ((f"https://html.duckduckgo.com/html/?q={consulta}", "a.result__a"),
                             (f"https://www.bing.com/search?q={consulta}&setlang=pt-BR", "li.b_algo h2 a")):
            try:
                page.goto(url, timeout=CONFIG["timeout_ms"], wait_until="domcontentloaded")
                page.wait_for_timeout(1200)
                hrefs = page.eval_on_selector_all(seletor, "els => els.map(e => e.href)")
            except Exception:
                hrefs = []
            for h in hrefs:
                if "duckduckgo.com/l/" in h:
                    h = unquote(parse_qs(urlparse(h).query).get("uddg", [h])[0])
                if any(x in h.lower() for x in HOSTS_IGNORADOS):
                    continue
                if h not in achados:
                    achados.append(h)
            if achados:
                break
        return achados[:8]

    def confere_site(self, info, url):
        texto = norm(info["titulo"] + " " + info["corpo"][:20000])
        hst = host(url)
        cidade_ok = norm(self.cidade) in texto or slug(self.cidade) in hst.replace("-", "")
        if not cidade_ok:
            return False
        if self.poder == "executivo":
            return "prefeitura" in texto or "municipio" in texto
        if self.poder == "camara":
            return "camara" in texto or ".leg.br" in hst or "vereador" in texto
        return "previd" in texto or "instituto" in texto

    def achar_site(self, page):
        if self.site_informado:
            url = self.site_informado if self.site_informado.startswith("http") else "https://" + self.site_informado
            info = self.abrir(page, url)
            if info:
                return url, info, "informado"
        for url in self.candidatos_padrao():
            self.log("Testando " + url)
            info = self.abrir(page, url)
            if info and self.confere_site(info, info["url_final"]):
                return info["url_final"], info, "endereço padrão"
            if info:
                self.log("  abriu, mas não parece ser o site do órgão: " + (info.get("titulo") or "")[:80])
        # site registrado na avaliação oficial do PNTP (endereços fora do padrão, ex.: cerrito.sc.gov.br)
        try:
            import oficial
            of = oficial.buscar(self.cidade, self.uf, self.poder)
        except Exception:
            of = None
        if of and of.get("site"):
            url = of["site"] if of["site"].startswith("http") else "https://" + of["site"]
            # o cadastro às vezes aponta uma página interna ou um subdomínio de serviço (ex.: busca de legislação):
            # tenta antes a página inicial do domínio principal
            principal = dominio_principal(host(url))
            raizes_site = []
            # plataformas de vários órgãos (ex.: cidade.portalfacil.com.br): o domínio principal é do fornecedor, não do órgão
            if not re.search(r"\.(gov|leg)\.br$", principal) and slug(self.cidade)[:8] not in principal:
                principal = host(url)
            if urlparse(url).path.strip("/") or urlparse(url).query or principal != host(url):
                raizes_site = ["https://www." + principal + "/", "https://" + principal + "/"]
            for u in raizes_site:
                self.log("Testando a página inicial do site registrado no PNTP: " + u)
                info = self.abrir(page, u)
                if info and self.confere_site(info, info["url_final"]):
                    return info["url_final"], info, "site registrado no PNTP"
            self.log("Testando o site registrado no PNTP: " + url)
            info = self.abrir(page, url)
            if info:
                return info["url_final"], info, "site registrado no PNTP"
        self.log("Endereço padrão não funcionou; buscando na internet…")
        for url in self.buscar_na_web(page):
            self.log("Testando resultado da busca: " + url)
            info = self.abrir(page, url)
            if info and self.confere_site(info, info["url_final"]):
                return info["url_final"], info, "busca na internet"
        return None, None, None

    # ------------------------------------------------------------ sinais da página
    def sinais(self, info):
        b = norm(info["botoes"] + " " + info["corpo"][:5000])
        hrefs = " ".join(l["href"].lower() for l in info["links"])
        return {
            "busca": info["busca"] or any(re.search(r"busca|pesquis", (l.get("href") or "").lower() + " " + norm(l.get("texto") or ""))
                                          for l in info["links"] if isinstance(l.get("href"), str)),
            "redes": bool(re.search(r"(facebook|instagram|youtube|twitter|x)\.com|tiktok\.com", hrefs)),
            "radar": "radardatransparencia" in hrefs or "radar da transparencia" in b,
            "acessibilidade": info["vlibras"] or "acessibilidade" in b or bool(info.get("widget_acess")),
            "contraste": "contraste" in b or bool(info.get("contraste")) or bool(info.get("widget_acess")),
            "fonte": bool(re.search(r"(?<![a-z])a\s?\+|aumentar (a )?(fonte|letra|texto)|diminuir (a )?(fonte|letra|texto)|tamanho (da|do) (fonte|texto)", b))
                     or bool(info.get("fonte_html")) or bool(info.get("widget_acess")),
            "mapa": "mapa do site" in b or bool(info.get("mapa_html")) or bool(re.search(r"mapa-do-site|sitemap|mapa-site", hrefs)),
            "breadcrumb": info["breadcrumb"],
        }

    def nos_de_secoes(self, info, prof, caminho):
        """Cada seção (título + texto até o próximo título) vira uma evidência própria,
        avaliada pelo que está escrito nela — como faz um avaliador humano."""
        secoes = info.get("secoes") or []
        if len(secoes) < 2:
            return []
        nos = []
        hoje = time.strftime("%Y-%m-%d")
        for s_ in secoes:
            texto = s_["texto"]
            datas = set()
            for d, m, a in RE_DATA.findall(texto):
                try:
                    iso = "%04d-%02d-%02d" % (int(a), int(m), int(d))
                    time.strptime(iso, "%Y-%m-%d")
                    if iso != hoje:
                        datas.add(iso)
                except ValueError:
                    pass
            no = {"url": info["url_final"].split("#")[0] + "#" + s_["ancora"], "tipo": "pagina", "secao": True,
                  "pagina": info["url_final"].split("#")[0], "prof": prof, "caminho": caminho + [s_["titulo"]],
                  "texto_link": s_["titulo"], "titulo": s_["titulo"], "rotulo": norm(s_["titulo"]),
                  "conteudo": norm(texto), "datas": sorted(datas),
                  "anos": sorted({int(a) for a in RE_ANO.findall(texto)}),
                  "exporta": bool(RE_EXPORTA.search(norm(texto))), "filtros": 0, "breadcrumb": info["breadcrumb"]}
            m_ = RE_ATUALIZACAO.search(norm(texto))
            if m_:
                no["atualizado_em"] = "%04d-%02d-%02d" % (int(m_.group(3)), int(m_.group(2)), int(m_.group(1)))
            nos.append(no)
        return nos

    def resumo_no(self, info, url, prof, caminho, texto_link, tipo="pagina"):
        no_colunas = norm(" | ".join((info or {}).get("colunas") or []))[:1500]
        no = {"url": url, "tipo": tipo, "prof": prof, "caminho": caminho, "texto_link": texto_link}
        if tipo == "documento":
            no["ext"] = urlparse(url).path.rsplit(".", 1)[-1].lower()
            nome_arq = unquote(urlparse(url).path.rsplit("/", 1)[-1])
            no["rotulo"] = norm(texto_link + " " + nome_arq.replace("_", " ").replace("-", " "))
            no["anos"] = sorted({int(a) for a in RE_ANO.findall(texto_link + " " + nome_arq)})
            return no
        hoje = time.strftime("%Y-%m-%d")
        datas = set()
        for d, m, a in RE_DATA.findall(info["corpo"] + " " + info.get("abas_texto", "")):
            try:
                iso = "%04d-%02d-%02d" % (int(a), int(m), int(d))
                time.strptime(iso, "%Y-%m-%d")
                if iso != hoje:  # datas geradas pelo sistema no dia da consulta não contam
                    datas.add(iso)
            except ValueError:
                pass
        textos = info["opcoes"] + " " + info["corpo"][:30000] + " " + info.get("abas_texto", "")[:20000]
        corpo_n = norm(info["corpo"])
        m = RE_ATUALIZACAO.search(corpo_n[:5000])
        if m and "betha" not in url and m.start() > len(corpo_n) - 1500:
            m = None  # carimbo de atualização do rodapé do site inteiro, não da informação
        if m:
            try:
                no["atualizado_em"] = "%04d-%02d-%02d" % (int(m.group(3)), int(m.group(2)), int(m.group(1)))
            except ValueError:
                pass
        no["anos_filtro"] = sorted({int(a) for a in info.get("anos_filtro", []) if a.isdigit()})
        caminho_url = re.sub(r"[^a-z0-9]+", " ", urlparse(url).path.lower())
        no.update({
            "titulo": info["titulo"], "rotulo": norm(texto_link + " | " + info["titulo"] + " | " + info["heads"] + " | " + caminho_url),
            "datas": sorted(datas), "anos": sorted({int(a) for a in RE_ANO.findall(textos)}),
            "exporta": bool(RE_EXPORTA.search(norm(info["botoes"]))),
            "filtros": info["campos"], "breadcrumb": info["breadcrumb"],
            "conteudo": norm(info["corpo"][:8000] + (" " + info["abas_texto"][:8000] if info.get("abas_texto") else "")),
            "rodape": norm(info["corpo"][-3000:]),
        })
        if no_colunas:
            no["colunas"] = no_colunas
        tab = (info or {}).get("tabela") if info else None
        if tab and tab.get("linhas"):
            no["tabela"] = resumo_tabela(tab)
        # consultas com tabela: quantidade de registros (0 = consulta vazia)
        mreg = re.search(r"registros encontrados:? ?(\d+)|(\d+) (?:obras?|registros?) localizad", norm(info["corpo"][:20000]))
        if mreg:
            no["registros"] = int(mreg.group(1) or mreg.group(2))
        return no

    def ler_pdfs(self, page, coleta):
        docs = [n for n in coleta["nos"] if n["tipo"] == "documento" and n.get("ext") == "pdf" and "conteudo" not in n]
        docs.sort(key=lambda n: n["prof"])
        lidos = 0
        for n in docs[:CONFIG.get("max_pdfs", 25)]:
            if time.time() - self.inicio > CONFIG["tempo_max_seg"]:
                break
            try:
                r = page.request.get(n["url"], timeout=20000)
                if not r.ok:
                    continue
                dados = r.body()
                if len(dados) > 8 * 1024 * 1024 or not dados.startswith(b"%PDF"):
                    continue
                texto = texto_pdf(dados)
                if texto is None:
                    self.log("  leitor de PDF indisponível; os PDFs serão avaliados só pelo nome")
                    return
                if not texto.strip():
                    continue  # PDF escaneado (imagem), sem texto
                hoje = time.strftime("%Y-%m-%d")
                datas = set()
                for d, m, a in RE_DATA.findall(texto):
                    try:
                        iso = "%04d-%02d-%02d" % (int(a), int(m), int(d))
                        time.strptime(iso, "%Y-%m-%d")
                        if iso <= hoje:
                            datas.add(iso)
                    except ValueError:
                        pass
                n["conteudo"] = norm(texto[:8000])
                n["datas"] = sorted(datas)
                n["anos"] = sorted(set(n.get("anos", [])) | {int(a) for a in RE_ANO.findall(texto) if int(a) <= int(hoje[:4])})
                lidos += 1
            except Exception:
                continue
        if lidos:
            self.log("PDFs lidos por dentro: %d" % lidos)

    def relevante(self, texto):
        t = norm(texto)
        return any(re.search(r"(?<![a-z0-9])" + re.escape(p), t) for p in self.termos)

    # ------------------------------------------------------------ execução
    def executar(self):
        coleta = {"cidade": self.cidade, "uf": self.uf, "poder": self.poder, "site": {"ok": False},
                  "portal": {}, "nos": [], "avisos": []}
        self._com_navegador(lambda page: self._executar(page, coleta))
        coleta["duracao_seg"] = round(time.time() - self.inicio)
        coleta["andamento"] = self.historico[-400:]
        return coleta

    def verificar_rapido(self):
        """Verificação rápida para calibração: abre só as páginas que o PNTP registrou como evidência deste órgão
        (2 a 3 minutos). Serve para medir se o robô lê do mesmo jeito que o avaliador as páginas que ele aceitou."""
        import oficial
        of = oficial.buscar(self.cidade, self.uf, self.poder) or {}
        coleta = {"cidade": self.cidade, "uf": self.uf, "poder": self.poder, "site": {"ok": False}, "portal": {},
                  "nos": [], "avisos": [], "modo": "rapido"}
        links = {}
        for cid, lk in (of.get("links") or {}).items():
            if isinstance(lk, str) and lk.startswith("http"):
                links.setdefault(lk.strip(), []).append(cid)

        def trabalho(page):
            self.log("Verificação rápida: %d páginas indicadas como evidência no PNTP" % len(links))
            for url, cids in links.items():
                if time.time() - self.inicio > CONFIG["tempo_max_seg"]:
                    coleta["avisos"].append("tempo máximo atingido na verificação rápida")
                    break
                rot = "link oficial " + ", ".join(cids)
                if eh_documento(url):
                    no = self.resumo_no(None, url, 1, ["link do PNTP"], rot, "documento")
                else:
                    info = self.abrir(page, url)
                    if not info:
                        coleta.setdefault("fora_do_ar", []).append({"url": url, "criterios": cids})
                        continue
                    no = self.resumo_no(info, info.get("url_final") or url, 1, ["link do PNTP"], rot)
                no["criterios_oficiais"] = cids
                no["raiz_ok"] = True
                coleta["nos"].append(no)
            self.ler_pdfs(page, coleta)

        self._com_navegador(trabalho)
        coleta["paginas_visitadas"] = len(coleta["nos"])
        coleta["duracao_seg"] = round(time.time() - self.inicio)
        coleta["andamento"] = self.historico[-400:]
        return coleta

    def reconferir(self, coleta_antiga, alvos):
        """Confere de novo só as pendências de uma avaliação salva.
        alvos: {criterio: {"urls": [...], "palavras": [...]}} — abre as evidências antigas, os links oficiais
        e os links novos do site/portal que tenham as palavras desses critérios."""
        import copy
        coleta = copy.deepcopy(coleta_antiga)
        coleta["andamento"] = []
        coleta["avisos"] = [a for a in coleta.get("avisos", []) if "limite de páginas" not in a]

        def trabalho(page):
            por_url = {}
            for n in coleta["nos"]:
                por_url.setdefault(canon(n["url"]), []).append(n)
            fila = []
            for cid, alvo in alvos.items():
                for u in alvo.get("urls", []):
                    if u and u.startswith("http") and u not in [f[0] for f in fila]:
                        fila.append((u, cid))
            palavras = sorted({norm(p_) for a in alvos.values() for p_ in a.get("palavras", []) if len(p_) >= 5})
            # páginas de entrada: site e portal, para achar o que foi publicado depois da última avaliação
            for u in [coleta.get("site", {}).get("url"), coleta.get("portal", {}).get("url")]:
                if not u:
                    continue
                info = self.abrir(page, u)
                if not info:
                    continue
                for lk in info.get("links", []):
                    href, texto = lk.get("href"), norm(lk.get("texto") or "")
                    if isinstance(href, str) and href.startswith("http") and any(
                            re.search(r"(?<![a-z0-9])" + re.escape(p_), texto) for p_ in palavras):
                        if canon(href) not in por_url and href not in [f[0] for f in fila]:
                            fila.append((href, None))
            self.log("Conferindo %d páginas ligadas a %d pendências…" % (len(fila[:60]), len(alvos)))
            for url, cid in fila[:60]:
                antigos = por_url.get(canon(url), [])
                base = antigos[0] if antigos else {"prof": 2, "caminho": ["conferência das pendências"], "texto_link": ""}
                if eh_documento(url):
                    continue
                info = self.abrir(page, url)
                if not info:
                    for n in antigos:  # a página saiu do ar
                        n["fora_do_ar"] = True
                    continue
                novo = self.resumo_no(info, url, base["prof"], base.get("caminho", []), base.get("texto_link") or info["titulo"])
                for k in ("criterio_oficial", "criterios_oficiais", "servico_externo", "raiz", "raiz_ok"):
                    if k in base:
                        novo[k] = base[k]
                if "raiz_ok" not in novo:
                    base_site = host(coleta.get("site", {}).get("url") or "")
                    r_, h_ = raiz(url), host(url)
                    novo["raiz"] = r_
                    novo["raiz_ok"] = r_ in coleta.get("raizes", []) or h_ == base_site or \
                        (bool(base_site) and h_.endswith("." + base_site) and r_ == h_)
                coleta["nos"] = [n for n in coleta["nos"] if canon(n["url"]) != canon(url)] + [novo]
                self.log("  conferido: %s" % (base.get("texto_link") or info["titulo"] or url)[:90])

        self._com_navegador(trabalho)
        coleta["reconferencia"] = {"data": time.strftime("%Y-%m-%d"), "criterios": sorted(alvos)}
        coleta["duracao_seg"] = round(time.time() - self.inicio)
        coleta["andamento"] = self.historico[-400:]
        return coleta

    def _com_navegador(self, trabalho):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            nav, ultimo_erro = None, ""
            # 1º: o Microsoft Edge instalado no Windows (navegador comum, atualizado, aceito pelos sites)
            # 2º: o Chrome instalado; 3º: o navegador interno do Playwright
            for canal in CONFIG["navegadores"]:
                try:
                    nav = p.chromium.launch(channel=canal, headless=not self.mostrar, args=CONFIG["args_navegador"]) if canal \
                        else p.chromium.launch(headless=not self.mostrar, args=CONFIG["args_navegador"])
                    self.log("Navegador do robô: %s %s" % (canal or "Chromium (interno)", nav.version))
                    break
                except Exception as erro:
                    ultimo_erro = erro
                    continue
            if nav is None:
                raise RuntimeError("Não consegui abrir nenhum navegador (Edge, Chrome ou o Chromium do robô). "
                                   "Rode o 1-instalar.bat de novo. Detalhe: %s" % (str(ultimo_erro).splitlines() or [""])[0][:200])
            versao = (nav.version or "150").split(".")[0]
            agente = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/%s.0.0.0 Safari/537.36 Edg/%s.0.0.0" % (versao, versao))
            ctx = nav.new_context(locale="pt-BR", viewport={"width": 1366, "height": 900}, ignore_https_errors=True,
                                  user_agent=agente, extra_http_headers={"Accept-Language": "pt-BR,pt;q=0.9"})
            page = Aba(ctx)
            try:
                trabalho(page)
            finally:
                ctx.close()
                nav.close()

    def _executar(self, page, coleta):
        self.log(f"Procurando o site: {self.cidade}/{self.uf} ({self.poder})")
        url_site, home, como = self.achar_site(page)
        if not url_site:
            coleta["avisos"].append("Site oficial não encontrado. Informe o endereço no campo opcional e tente de novo.")
            self.log("Site não encontrado.")
            return
        self.log(f"Site encontrado ({como}): {url_site}")
        if not any("transparencia" in norm((l.get("texto") or "") + " " + (l.get("href") or "") + " " + (l.get("menu") or ""))
                   for l in home.get("links", [])):
            # a página inicial é a porta de entrada: se o link da transparência ainda não apareceu (menu montado por
            # script, site lento ou computador ocupado), espera e lê de novo antes de concluir que ele não existe
            try:
                page.wait_for_timeout(6000)
                links = page.evaluate(JS_COLETA)["links"]
                if len(links) >= len(home.get("links", [])):
                    home["links"] = links
                    self.log("Página inicial lida de novo (%d links)." % len(links))
            except Exception:
                pass
        coleta["site"] = {"ok": True, "url": url_site, "como": como, "tempo": home["tempo"]}
        coleta["orgao"] = home["titulo"][:120]
        coleta["home"] = {"sinais": self.sinais(home)}
        coleta["nos"].append(self.resumo_no(home, url_site, 0, [], "Página inicial"))

        # link do portal da transparência na página inicial
        def volta_para_inicio(href):
            return isinstance(href, str) and canon(href) in (canon(url_site), canon(home.get("url_final", url_site)))

        def links_transparencia(h):
            return [l for l in h["links"] if isinstance(l.get("href"), str) and l["href"].startswith("http")
                    and "transparencia" in norm(l["texto"] + " " + l["href"]) and not volta_para_inicio(l["href"])
                    and "radar" not in norm(l["texto"] + " " + l["href"]) and not portal_de_outra_esfera(l["href"])]

        if not any("transparencia" in norm(l.get("menu", "")) for l in home["links"]):
            try:  # menu "Transparência" que só carrega as opções depois do clique
                if page.evaluate(JS_ABRE_MENU_TRANSPARENCIA):
                    page.wait_for_timeout(2500)
                    antes = {l.get("href") for l in home["links"]}
                    depois = page.evaluate(JS_COLETA)["links"]
                    novos = [dict(l, menu="Transparência") for l in depois
                             if l.get("href") not in antes and isinstance(l.get("href"), str) and l["href"].startswith("http")]
                    if novos:
                        self.log("Menu Transparência aberto com clique: %d opções" % len(novos))
                        home["links"] = home["links"] + novos
            except Exception:
                pass

        links_transp = [l for l in home["links"] if isinstance(l.get("href"), str) and l["href"].startswith("http")
                        and "transparencia" in norm(l["texto"] + " " + l["href"]) and not volta_para_inicio(l["href"])
                        and "radar" not in norm(l["texto"] + " " + l["href"]) and not portal_de_outra_esfera(l["href"])]
        def raiz_betha(href):  # página inicial do portal Betha (e não uma consulta específica)
            return bool(re.search(r"betha\.cloud/?#/[^/?]+/?$", href))

        links_transp.sort(key=lambda l: (not l["visivel"], "portal" not in norm(l["texto"]) and not raiz_betha(l["href"]),
                                         "transparencia" not in norm(l["texto"]) and not raiz_betha(l["href"]), l["y"]))
        menu_transp = [l for l in home["links"] if "transparencia" in norm(l.get("menu", ""))]
        portal = coleta["portal"]
        if menu_transp and not any("portal" in norm(l["texto"]) or raiz_betha(l["href"]) for l in links_transp[:1]):
            # o portal é um menu suspenso "Transparência" na própria página inicial
            portal.update(link_na_capa=True, link_texto=menu_transp[0]["menu"] + " (menu)", link_no_topo=True, menu=True,
                          url=url_site, tempo=home["tempo"], cliques=0, login=home["senha"],
                          betha=any("betha" in (l.get("href") or "") for l in menu_transp), sinais=self.sinais(home))
            self.log('Portal da transparência: menu "%s" com %d opções na página inicial' % (menu_transp[0]["menu"], len(menu_transp)))
        elif links_transp:
            lk = links_transp[0]
            portal.update(link_na_capa=lk["visivel"] or bool(lk.get("menu")),  # item de menu suspenso também está na capa
                           link_texto=lk["texto"] or lk["href"], link_no_topo=lk["y"] < 900,
                          alvo=lk["href"])
            self.log(f'Link do portal na página inicial: "{portal["link_texto"]}"')
        else:
            self.log("Não achei link de transparência na página inicial; vou procurar navegando.")
            if len(home.get("links", [])) < 10:
                aviso = ("O site oficial abriu quase vazio para o robô (%d links) — provável proteção contra robôs. "
                         "A nota abaixo NÃO representa o portal: rode de novo marcando 'Mostrar o navegador' "
                         "ou informe o endereço do portal da transparência no campo opcional." % len(home.get("links", [])))
                self.log(aviso)
                coleta.setdefault("avisos", []).append(aviso)
                coleta["site_bloqueado"] = True

        base_site = host(url_site)
        raizes = {raiz(url_site)}
        if portal.get("alvo"):
            raizes.add(raiz(portal["alvo"]))
        fora_da_raiz = coleta.setdefault("fora_da_raiz", [])

        def raiz_aceita(url):
            r_ = raiz(url)
            if r_ in raizes:
                return True
            h_ = host(url)
            # subdomínios do próprio site (ex.: esic.cidade.uf.gov.br), mas não plataformas multi-órgão
            return h_ == base_site or (h_.endswith("." + base_site) and r_ == h_)

        # navegação em largura: sempre abre primeiro o que está a menos cliques
        fila, seq = [], 0
        visitados = {canon(url_site)}
        docs_vistos = set()

        links_do_portal = set()

        def dentro_portal(url):
            if canon(url) in links_do_portal:
                return True
            hst = host(url)
            if "betha" in hst and "transparencia" in hst:
                return True
            if not portal.get("url") or portal.get("menu"):
                return False
            if host(portal["url"]) != host(url_site):
                return host(url) == host(portal["url"])
            base = canon(portal["url"]).split("?")[0].split("#")[0]
            base = re.sub(r"/(index|default|inicio|home)[^/]*$", "", base)
            return canon(url).startswith(base)

        def enfileirar(info, prof, caminho, origem_portal=False):
            nonlocal seq
            for l in info["links"]:
                href = l.get("href")
                if not isinstance(href, str) or not href.startswith("http") or any(x in href.lower() for x in ("mailto:", "javascript:", "tel:")):
                    continue
                texto = l.get("texto") or ""
                # detalhes de registros, avaliação e impressão não são menus
                if "/detalhe/" in href or re.search(r"ver detalhamento|avalie (este|nosso) portal|imprimir|ir para o|alternativas$", norm(texto)) \
                        or re.search(r"betha\.cloud/?#/?$", href):
                    continue
                # notícias e chamadas longas não são menus
                if len(texto) > 90 or re.match(r"^\s*\d{1,2}/\d{1,2}/\d{2,4}", texto) or len(texto.split()) >= 10:
                    continue  # manchetes de notícia não são menus
                if re.search(r"/noticia|/imprensa/noticias|/news/", href.lower()) or re.search(r"betha\.cloud/?#(?!/)", href):
                    continue  # notícias e âncoras internas do portal Betha (#card-consulta, #menu-cards)
                mapa_site = prof == 0 and re.match(r"mapa do site|mapa do portal|sitemap", norm(texto)) and not dentro_portal(href)
                if mapa_site and canon(href) not in visitados:
                    seq += 1
                    heapq.heappush(fila, (prof + 1, 0, seq, href, caminho + [texto], texto))
                    continue
                if eh_documento(href):
                    if canon(href) not in docs_vistos and (self.relevante(texto) or self.relevante(unquote(href).replace("-", " ").replace("_", " "))):
                        docs_vistos.add(canon(href))
                        coleta["nos"].append(self.resumo_no(None, href, prof + 1, caminho + [texto], texto, "documento"))
                    continue
                hst = host(href)
                # portal Betha do próprio órgão: aceito quando é linkado pelo site ou pelo portal, e só um código de órgão
                if "betha" in hst and "transparencia" in hst and raiz(href) not in raizes \
                        and not any(r_.startswith(hst + "#") for r_ in raizes) and (prof <= 1 or origem_portal):
                    raizes.add(raiz(href))
                    self.log("Raiz do portal Betha do órgão: " + raiz(href))
                e_portal = portal.get("alvo") and canon(href) == canon(portal["alvo"])
                if not raiz_aceita(href) and not e_portal:
                    if raiz(href) not in [x["raiz"] for x in fora_da_raiz] and not any(x in hst for x in HOSTS_IGNORADOS) \
                            and self.relevante(texto):
                        fora_da_raiz.append({"raiz": raiz(href), "url": href, "texto": texto[:80]})
                    # serviços externos (Fala.BR, e-SIC de terceiros) ficam anotados, sem visitar; só valem para canais de atendimento
                    if self.relevante(texto) and not any(x in hst for x in HOSTS_IGNORADOS) and canon(href) not in docs_vistos:
                        docs_vistos.add(canon(href))
                        no_link = self.resumo_no(None, href, prof + 1, caminho + [texto], texto, "documento")
                        no_link.update(tipo="link", ext="")
                        coleta["nos"].append(no_link)
                    if self.relevante(texto) and not any(x in hst for x in HOSTS_IGNORADOS) and canon(href) not in docs_vistos:
                        docs_vistos.add(canon(href))
                        no_link = self.resumo_no(None, href, prof + 1, caminho + [texto], texto, "documento")
                        no_link.update(tipo="link", ext="")
                        coleta["nos"].append(no_link)
                    continue
                if any(x in hst for x in HOSTS_IGNORADOS):
                    continue
                # no site institucional só seguimos menus relevantes; dentro do portal, seguimos tudo
                no_portal = dentro_portal(href) or (origem_portal and self.relevante(texto)) \
                    or "transparencia" in norm(l.get("menu", ""))
                if not (e_portal or no_portal or self.relevante(texto)):
                    continue
                if canon(href) in visitados:
                    continue
                if no_portal:
                    links_do_portal.add(canon(href))  # link oferecido pelo próprio portal
                prioridade = 0 if (e_portal or no_portal) else 1
                seq += 1
                heapq.heappush(fila, (prof + 1, prioridade, seq, href, caminho + [texto or href], texto))

        try:  # portal Betha que o próprio órgão cadastrou no PNTP (para quando o site leva à página genérica da Betha)
            import oficial
            of_links = (oficial.buscar(self.cidade, self.uf, self.poder) or {}).get("links", {})
            codigos_betha = collections.Counter(raiz(lk) for lk in of_links.values()
                                                if isinstance(lk, str) and "betha" in host(lk) and "#" in raiz(lk))
        except Exception:
            codigos_betha = collections.Counter()
        betha_oficial_usado = False

        enfileirar(home, 0, [])
        paginas = 1
        paginas_site = 1
        while fila:
            if paginas >= CONFIG["max_paginas"] or time.time() - self.inicio > CONFIG["tempo_max_seg"]:
                coleta["avisos"].append("A navegação parou no limite de páginas/tempo; parte do portal pode não ter sido vista.")
                break
            prof, _, _, url, caminho, texto = heapq.heappop(fila)
            if canon(url) in visitados or prof > CONFIG["max_profundidade"]:
                continue
            fora_do_portal = portal.get("url") and not dentro_portal(url) and not (
                portal.get("alvo") and canon(url) == canon(portal["alvo"]))
            if fora_do_portal or not portal.get("url"):
                if paginas_site >= CONFIG["max_paginas_site"] and portal.get("url"):
                    continue
                paginas_site += 1
            visitados.add(canon(url))
            self.log(f"[{prof} clique(s)] {' › '.join(caminho)[-140:]}")
            info = self.abrir(page, url)
            paginas += 1
            if not info:
                continue
            visitados.add(canon(info["url_final"]))
            no = self.resumo_no(info, info["url_final"], prof, caminho, texto)
            coleta["nos"].append(no)
            coleta["nos"].extend(self.nos_de_secoes(info, prof, caminho))

            # primeira página do portal da transparência
            e_portal = (portal.get("alvo") and canon(url) == canon(portal["alvo"])) or \
                       (not portal.get("url") and "transparencia" in norm(texto) and prof <= 2)
            if e_portal and not portal.get("url"):
                portal.update(url=info["url_final"], tempo=info["tempo"], cliques=prof, login=info["senha"],
                              betha="betha" in info["url_final"].lower() or "betha" in norm(info["corpo"][-3000:] + info["botoes"][-3000:]),
                              sinais=self.sinais(info))
                raizes.add(raiz(info["url_final"]))
                self.log(f"Portal da transparência: {info['url_final']} (raiz: {raiz(info['url_final'])})")
                if info["senha"]:
                    coleta["avisos"].append("O portal pediu login: portais com login não são avaliados pela ATRICON.")
            sem_betha = not any("betha" in r_ and "#" in r_ for r_ in raizes)
            if not betha_oficial_usado and codigos_betha and sem_betha and paginas >= 12 \
                    and codigos_betha.most_common(1)[0][1] >= 3:
                # o site não levou (ainda) a nenhum portal Betha, mas o órgão cadastrou no PNTP várias evidências no
                # portal Betha dele (o código depois do # identifica a entidade): abre esse portal cedo, para não gastar
                # o tempo da navegação só nas páginas do site
                betha_oficial_usado = True
                r_of = codigos_betha.most_common(1)[0][0]
                raizes.add(r_of)
                h_, cod = r_of.split("#", 1)
                seq += 1
                heapq.heappush(fila, (2, 0, -seq, "https://%s/#/%s" % (h_, cod), ["Portal Betha do órgão (cadastro no PNTP)"],
                                      "Portal da Transparência"))
                coleta.setdefault("avisos", []).append(
                    "O site não levou ao portal Betha que o órgão cadastrou no PNTP; o robô abriu esse portal diretamente "
                    "(confira se há link para ele na página inicial do site).")
                self.log("O site não levou ao portal Betha; abro o portal do órgão cadastrado no PNTP: " + r_of)
            if not betha_oficial_usado and codigos_betha and "betha" in host(info["url_final"]) \
                    and "#" not in raiz(info["url_final"]) and sem_betha:
                # o site levou à página genérica da Betha, sem o código do órgão: usa o portal cadastrado no PNTP
                betha_oficial_usado = True
                r_of = codigos_betha.most_common(1)[0][0]
                raizes.add(r_of)
                h_, cod = r_of.split("#", 1)
                seq += 1
                heapq.heappush(fila, (prof, 0, seq, "https://%s/#/%s" % (h_, cod), caminho + ["Portal Betha do órgão (cadastro no PNTP)"],
                                      "Portal da Transparência"))
                self.log("O site levou à página genérica da Betha; uso o portal do órgão cadastrado no PNTP: " + r_of)
            if prof < CONFIG["max_profundidade"]:
                enfileirar(info, prof, caminho, origem_portal=bool(e_portal) or (bool(portal.get("url")) and dentro_portal(url)))

        # confere as evidências da avaliação oficial do PNTP que a navegação não alcançou
        try:
            import oficial
            of = oficial.buscar(self.cidade, self.uf, self.poder)
        except Exception:
            of = None
        if of:
            todos = [(cid, lk) for cid, lk in of["links"].items() if lk.startswith("http") and "D" in of["criterios"].get(cid, "")]
            coleta["raizes_oficiais"] = sorted({raiz(lk) for _, lk in todos})
            # serviços próprios do órgão em outra plataforma (saúde, matrícula, ouvidoria, leis municipais):
            # valem para os critérios de atendimento/legislação quando o endereço é do próprio município
            apelidos = {slug(self.cidade)}
            rotulo_site = host(url_site).split(".")[0] if url_site else ""
            if len(rotulo_site) >= 5 and rotulo_site not in ("prefeitura", "camara", "portal"):
                apelidos.add(re.sub(r"^(pm|cm|camara|prefeitura)", "", rotulo_site) or rotulo_site)
            apelidos.discard("")
            def servico_do_orgao(cid, lk):
                limpo = re.sub(r"[^a-z0-9]", "", lk.lower())
                return cid in EXTERNOS_SERVICOS and any(a in limpo for a in apelidos) and "transparencia" not in host(lk)
            outra_raiz = [(cid, lk) for cid, lk in todos if not raiz_aceita(lk) and not servico_do_orgao(cid, lk)]
            if outra_raiz:
                self.log("A avaliação oficial usou %d evidências em outra raiz (%s); elas não serão contadas."
                         % (len(outra_raiz), ", ".join(sorted({raiz(lk) for _, lk in outra_raiz}))[:200]))
            coleta["oficial_outra_raiz"] = [{"criterio": c_, "url": l_} for c_, l_ in outra_raiz]
            # páginas oficiais que a navegação já abriu: marca o critério nelas
            por_url = {}
            for n_ in coleta["nos"]:
                por_url.setdefault(canon(n_["url"]), []).append(n_)
            for cid, lk in todos:
                for n_ in por_url.get(canon(lk), []):
                    n_.setdefault("criterios_oficiais", [])
                    if cid not in n_["criterios_oficiais"]:
                        n_["criterios_oficiais"].append(cid)
            pendentes = [(cid, lk) for cid, lk in todos if (raiz_aceita(lk) or servico_do_orgao(cid, lk))
                         and canon(lk) not in visitados and canon(lk) not in por_url]
            if pendentes:
                self.log(f"Conferindo {len(pendentes)} evidências da avaliação oficial do PNTP {of['ciclo']}...")
            # a varredura de anos anteriores leva de 40 a 90 s por consulta: nesta fase, achar a página vale mais
            self.sem_varredura = time.time() - self.inicio > CONFIG["tempo_max_seg"] - 300
            for cid, lk in pendentes[:60]:
                if time.time() - self.inicio > CONFIG["tempo_max_seg"] + 600:
                    self.log("  parei a conferência das evidências oficiais no limite de tempo")
                    break
                if eh_documento(lk):
                    no = self.resumo_no(None, lk, 9, ["link da avaliação oficial"], "link oficial " + cid, "documento")
                else:
                    info = self.abrir(page, lk)
                    paginas += 1
                    if not info:
                        if servico_do_orgao(cid, lk):
                            # sites de legislação e serviços costumam bloquear robôs: fica anotado o link para conferência
                            no = self.resumo_no(None, lk, 9, ["link da avaliação oficial"], "link oficial " + cid, "documento")
                            no.update(tipo="link", ext="", criterio_oficial=cid, servico_externo=True)
                            coleta["nos"].append(no)
                            self.log(f"  {cid}: o site {host(lk)} bloqueou o robô; link anotado para conferência")
                            continue
                        self.log(f"  {cid}: link oficial não abre mais")
                        continue
                    no = self.resumo_no(info, info["url_final"], 9, ["link da avaliação oficial"], "link oficial " + cid)
                no["criterio_oficial"] = cid
                no["servico_externo"] = not raiz_aceita(lk)
                coleta["nos"].append(no)

        # memória do órgão: onde cada informação estava na última avaliação, ou onde a equipe indicou
        try:
            import aprendizado
            memoria = aprendizado.memoria_orgao(aprendizado.chave_orgao(self.cidade, self.uf, self.poder))
        except Exception as erro:
            self.log("Aviso: memória do órgão não carregada — %s" % erro)
            memoria = {}
        if memoria:
            por_url_m = {}
            for n_ in coleta["nos"]:
                por_url_m.setdefault(canon(n_["url"]), []).append(n_)
            abrir_m = []
            for cid, m in memoria.items():
                campo = "criterios_equipe" if m.get("fonte") == "equipe" else "criterios_memoria"
                ja = por_url_m.get(canon(m.get("url") or ""), [])
                for n_ in ja:
                    n_.setdefault(campo, [])
                    if cid not in n_[campo]:
                        n_[campo].append(cid)
                if not ja and m.get("url") and (m.get("fonte") == "equipe" or raiz_aceita(m["url"])):
                    abrir_m.append((cid, m, campo))
            self.log("Memória do órgão: %d informações já localizadas antes; conferindo %d endereços que a navegação não abriu."
                     % (len(memoria), len(abrir_m)))
            for cid, m, campo in abrir_m[:40]:
                if time.time() - self.inicio > CONFIG["tempo_max_seg"] + 400:
                    break
                url_m = m["url"]
                if eh_documento(url_m):
                    no = self.resumo_no(None, url_m, 9, ["memória do órgão"], m.get("frase") or ("memória " + cid), "documento")
                else:
                    info = self.abrir(page, url_m)
                    paginas += 1
                    if not info:
                        self.log(f"  {cid}: o endereço guardado saiu do ar ({url_m[:80]})")
                        continue
                    no = self.resumo_no(info, info["url_final"], 9, ["memória do órgão"], m.get("frase") or info["titulo"])
                no[campo] = [cid]
                coleta["nos"].append(no)

        # lê o texto dos PDFs encontrados (data, exercício, número da norma), até o limite
        self.ler_pdfs(page, coleta)

        coleta["raizes"] = sorted(raizes)
        for n_ in coleta["nos"]:
            n_["raiz"] = raiz(n_["url"])
            n_["raiz_ok"] = (n_["tipo"] == "documento" and not n_.get("criterio_oficial")) or raiz_aceita(n_["url"])
        coleta["paginas_visitadas"] = paginas
        self.log(f"Navegação concluída: {paginas} páginas abertas, {len([n for n in coleta['nos'] if n['tipo'] == 'documento'])} documentos anotados.")


if __name__ == "__main__":
    import sys
    from avaliacao import avaliar, gerar_html
    cidade, uf, poder = sys.argv[1], sys.argv[2], sys.argv[3]
    coleta = Robo(cidade, uf, poder, mostrar=True).executar()
    res = avaliar(coleta)
    with open("teste.html", "w", encoding="utf-8") as f:
        f.write(gerar_html(res))
    print(json.dumps({"indice": res["indice"], "nivel": res["nivel"]}, ensure_ascii=False))
