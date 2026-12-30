"""Robô dos Indicadores GDM: lê o relatório de CPI no SAP Analytics Cloud e grava no portal, sem ninguém baixar planilha.

    python robo/sap_gdm.py teste     → lê e confere tudo, mostra só os totais e NÃO grava nada
    python robo/sap_gdm.py gravar    → lê, confere e grava a posição de hoje

Como ele lê (pensado para aguentar mudança de tela):
  1. entra com SAP_NAME / SAP_SENHA;
  2. acha a história do mês pelo nome ("CPI - AAAAMM") na lista de arquivos;
  3. abre cada página pelo ENDEREÇO (…&page=N), sem clicar em botão; se isso falhar, usa as setas de página;
  4. pega os números na resposta do sistema (a mesma da aba Rede do Inspecionar), não na tela.
     A tabela é reconhecida pelas colunas, então trocar a ordem ou o nome das páginas não atrapalha.
Na dúvida, não grava: o portal continua com a última posição boa e alguém envia as planilhas em Carga diária.

O repositório é PÚBLICO: nunca imprimir nome ou código de cliente, endereço do SAP, usuário ou resposta do sistema.
"""
import os, sys, re, json, time, datetime, unicodedata
from zoneinfo import ZoneInfo
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "supabase"))

FUSO = ZoneInfo("America/Sao_Paulo")
E = lambda *ks: next((os.environ[k].strip() for k in ks if os.environ.get(k, "").strip()), "")
USUARIO, SENHA = E("SAP_NAME", "SAP_USUARIO"), E("SAP_SENHA")
# SAP_ENDERECO = o link da pasta dos relatórios de CPI (ou de um relatório), copiado da barra do navegador
LINK = E("SAP_ENDERECO")
_p = lambda rx: (re.search(rx, LINK, re.I) or [""] * 2)[1]
BASE, PASTA, HISTORIA = _p(r"^(https?://[^/\s]+)"), _p(r"/f/([0-9A-F]{16,})"), _p(r"/s2?/([0-9A-F]{16,})")
APP = "/sap/fpa/ui/app.html"
LIMITE = 100000                 # a tela pede 500 linhas; o robô pede todas
ORDEM = [1, 2, 5, 3, 4, 6, 7, 8, 9, 10, 11, 12]


class Falha(Exception):
    """motivo em português, sem dado sensível. bloquear=True: não tentar de novo sozinho (ex.: senha recusada)"""
    def __init__(self, msg, bloquear=False, passo=""):
        super().__init__(msg); self.bloquear, self.passo = bloquear, passo


def limpa(t):
    t = str(t)
    for s in (SENHA, USUARIO, LINK, BASE, re.sub(r"^https?://", "", BASE), PASTA, HISTORIA):
        if s: t = re.sub(re.escape(s), "***", t, flags=re.I)
    return re.sub(r"https?://[^\s\"')]+", "(endereço)", t)


def diz(*a): print(datetime.datetime.now(FUSO).strftime("%H:%M:%S"), limpa(" ".join(map(str, a))), flush=True)
def banco(metodo, caminho, corpo=None, extra=None):
    """fala com o Supabase; se não der, vira Falha em português (o robô só entra no SAP se o portal estiver respondendo)"""
    import publicar_supabase as P
    try: return P.req(metodo, caminho, corpo, extra=extra)
    except (SystemExit, OSError) as e:
        m = str(e)
        if "gel_" in caminho and re.search(r"404|PGRST20|42P01|does not exist|schema cache|Só o administrador", m): raise Falha("O portal ainda não está pronto para a carga: rode o supabase/geladeiras.sql mais recente no Supabase.", passo="portal")
        t = re.search(r'"message"\s*:\s*"([^"]{1,160})"', m)
        raise Falha("O portal não respondeu" + (f": {t[1]}" if t else ". Confira SUPABASE_SERVICE_KEY e se o Supabase está no ar."), passo="portal")


def hoje(): return datetime.datetime.now(FUSO).date()
def nk(t): return re.sub(r"[^a-z0-9%]+", " ", "".join(c for c in unicodedata.normalize("NFD", str(t or "")) if not unicodedata.combining(c)).lower()).strip()


# ============================ leitura das respostas do SAP ============================
def grades(o):
    if isinstance(o, dict):
        if isinstance(o.get("Grids"), list): yield from o["Grids"]
        else:
            for v in o.values(): yield from grades(v)
    elif isinstance(o, list):
        for v in o: yield from grades(v)


def _vals(x): return (x or {}).get("Values") or []


def num(v):
    try: return float(v) if v not in (None, "") else 0.0
    except (TypeError, ValueError): return 0.0


def tabela(g):
    """grade do SAP → {dims, cols, linhas:[({dim: valor}, total?, {coluna: número})], n, total}; None se não for tabela de medidas"""
    eixos = g.get("Axes") or []
    if len(eixos) < 2 or not eixos[0].get("Dimensions") or not eixos[1].get("Dimensions"): return None
    L, C = eixos[0], eixos[1]
    def membros(eixo, k, desc=False):
        d = eixo["Dimensions"][k]; at = d.get("Attributes") or []
        if not at: return [], []
        a = next((x for x in at if "description" in str(x.get("Name", "")).lower()), at[0]) if desc else next((x for x in at if x.get("IsKey")), at[0])
        idx = _vals((eixo["Tuples"][k] or {}).get("MemberIndexes")); vs = a.get("Values") or []; mt = _vals(d.get("MemberTypes"))
        return [vs[i] if 0 <= i < len(vs) else None for i in idx], [bool(mt[i]) if 0 <= i < len(mt) else False for i in idx]
    dims = [d["Name"] for d in L["Dimensions"]]
    cols = [nk(x) for x in membros(C, 0, True)[0]]
    lin = [membros(L, k) for k in range(len(dims))]
    n = L.get("TupleCount") or 0; cel = _vals((g.get("Cells") or {}).get("Values")); nc = len(cols)
    if not nc or len(cel) < n * nc or any(len(v) < n for v, _ in lin): return None
    out = []
    for i in range(n):
        out.append(({dims[k]: lin[k][0][i] for k in range(len(dims))}, any(lin[k][1][i] for k in range(len(dims))), {cols[j]: num(cel[i * nc + j]) for j in range(nc)}))
    medidas = any("[measures]" in str(x.get("Name", "")).lower() for x in C["Dimensions"][0].get("Attributes") or [])
    return {"dims": dims, "cols": cols, "medidas": medidas, "linhas": out, "n": n, "total": L.get("TupleCountTotal") or n}


def dim(t, *partes): return next((d for d in t["dims"] if any(p in d.upper() for p in partes)), None)
def col(t, *nomes): return next((c for n in nomes for c in t["cols"] if c == n), None) or next((c for n in nomes for c in t["cols"] if c.startswith(n)), None)


def qual(t):
    """reconhece a tabela pelo conteúdo, não pelo nome da página"""
    cli, sup, ger, rota = dim(t, "CD_CLIENTE"), dim(t, "SUPERVIS"), dim(t, "GERENCIA"), dim(t, "ROTA")
    if cli and ger and sup and dim(t, "ULTIMA_COMPRA") and col(t, "qtd venda zero", "real venda zero"): return "VZ"
    if not ger or cli or rota or not col(t, "base instalada") or not col(t, "real venda zero"): return None
    if len(t["dims"]) == 1 and col(t, "equipamento perdido") and col(t, "real cpi"): return "CPI"
    if len(t["dims"]) == 2 and sup: return "SV"
    return None


def gc(v):
    m = re.match(r"^gc\s*\.?\s*(.+)$", str(v or "").strip(), re.I); return "GC. " + re.sub(r"\s+", "", m[1]).upper() if m else None
def sv(v): return re.sub(r"\s+", "", re.sub(r"^\s*sv\s*\.?", "", str(v or ""), flags=re.I)).upper()


def data_iso(v):
    s = str(v or "").strip()
    if not s: return None
    if m := re.match(r"^(\d{4})-(\d{2})-(\d{2})", s): return "-".join(m.groups())
    if m := re.match(r"^(\d{4})(\d{2})(\d{2})$", s): return "-".join(m.groups())
    if m := re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", s): return f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}"
    return None


def linhas_vz(t):
    if t["n"] < t["total"]: raise Falha(f"O SAP entregou só {t['n']} das {t['total']} linhas de venda zero.", passo="lista de clientes")
    D = {k: dim(t, *p) for k, p in dict(cod=("CD_CLIENTE",), nome=("FANTASIA",), dia=("DIA_VIS",), gc=("GERENCIA",), sv=("SUPERVIS",), rota=("ROTA",), lote=("LOTE",), ult=("ULTIMA_COMPRA",)).items()}
    q = col(t, "qtd venda zero", "real venda zero"); M = {}; ruins = 0
    for d, tot, c in t["linhas"]:
        n = c[q]
        if tot or n <= 0: continue
        cod, g, s = str(d[D["cod"]] or "").strip(), gc(d[D["gc"]]), sv(d[D["sv"]])
        if not re.fullmatch(r"\d+", cod) or not g or not s or n != int(n): ruins += 1; continue
        ult, lt = data_iso(d[D["ult"]]), str(d.get(D["lote"]) or "").strip().upper().replace("COCA-COLA", "COCA COLA")
        x = M.setdefault(cod, dict(cod=cod, nome=str(d.get(D["nome"]) or "").strip() or cod, gc=g, sv=s, rota=str(d.get(D["rota"]) or "").strip(), dia=str(d.get(D["dia"]) or "").strip(), ult=None, q=0, _l=set()))
        x["q"] += int(n); x["ult"] = max(filter(None, (x["ult"], ult)), default=None)
        if lt: x["_l"].add(lt)
    if ruins: raise Falha(f"{ruins} linha(s) de venda zero vieram com dado inválido.", passo="lista de clientes")
    out = []
    for x in M.values():
        l = x.pop("_l"); out.append({**x, "lote": "" if l <= {"COCA COLA"} else ", ".join(sorted(l))})
    return out


def linhas_cpi(t):
    k = dict(base=("base instalada",), vz=("real venda zero",), perdidas=("equipamento perdido",), meta=("meta comodato cpi",), meta_vz=("meta comodato vdz", "meta comodato venda zero"), inst_liq=("instalacao liquida",), meta_inst=("meta comodato inst",))
    K = {a: col(t, *b) for a, b in k.items()}; falta = [a for a in ("base", "vz", "perdidas", "meta") if not K[a]]
    if falta: raise Falha("Faltam colunas na página de gerências: " + ", ".join(falta) + ".", passo="CPI")
    g, real = t["dims"][0], col(t, "real cpi"); out, meta, dif = [], None, 0
    for d, tot, c in t["linhas"]:
        if tot or not gc(d[g]):
            if tot: meta = c[K["meta"]] or None
            continue
        x = dict(gc=gc(d[g]), **{a: (c[K[a]] if K[a] else 0.0) for a in k})
        for a in ("base", "vz", "perdidas", "inst_liq"): x[a] = int(round(x[a]))
        if x["base"] <= 0 or not 0 < x["meta"] <= 1: raise Falha(f"CPI com dado inválido na {x['gc']}.", passo="CPI")
        if abs(1 - (x["vz"] + x["perdidas"]) / x["base"] - c[real]) > .0006: dif += 1
        out.append(x)
    if dif: raise Falha(f"Em {dif} gerência(s) o CPI do SAP não bate com 100% − venda zero − perdidas. A regra ou a coluna pode ter mudado.", passo="CPI")
    return out, meta


def linhas_sv(t):
    b, v, i, p = col(t, "base instalada"), col(t, "real venda zero"), col(t, "instalacao liquida"), col(t, "equipamento perdido")
    g, s = dim(t, "GERENCIA"), dim(t, "SUPERVIS"); out = []
    for d, tot, c in t["linhas"]:
        if tot or not gc(d[g]) or not sv(d[s]) or c[b] <= 0: continue
        out.append(dict(sv=sv(d[s]), gc=gc(d[g]), base=int(round(c[b])), vz=int(round(c[v])), inst_liq=int(round(c[i])) if i else 0, perdidas=int(round(c[p])) if p else None))
    return out


# ============================ navegação ============================
USU = ("input[type=email]", "#j_username", "input[name=loginfmt]", "input[name*=user i]:not([type=hidden])", "input[id*=user i]:not([type=hidden])", "input[name*=mail i]", "input[type=text]")


class Sap:
    def __init__(self, page):
        self.p, self.resp, self.tab, self.meses, self.nomes, self.arqs, self.vistas, self.logado, self.servico = page, [], {}, set(), set(), {}, [], False, 0
        page.on("response", lambda r: self.resp.append(r) if re.search(r"/GetResponse|/contentlib|/sap/fpa/services/", r.url) else None)
        page.context.route(re.compile(r"/ina/service/v\d+/GetResponse"), self.mais_linhas)

    def mais_linhas(self, route):
        """a lista de clientes é pedida de 500 em 500: troca o limite no próprio pedido do relatório"""
        try:
            b = route.request.post_data
            if b and "ResultSetFeatureRequest" in b:
                j = json.loads(b); mudou = False
                for x in j.get("Batch") or [j]:
                    de = (x.get("Analytics") or {}).get("Definition") or {}; nomes = " ".join(d.get("Name", "") for d in de.get("Dimensions") or [])
                    ctx = (x.get("ClientInfo") or {}).get("Context") or {}
                    if ctx.get("StoryName"): self.nomes.add(ctx["StoryName"])
                    sub = (de.get("ResultSetFeatureRequest") or {}).get("SubSetDescription") or {}
                    if "CD_CLIENTE" in nomes and "ULTIMA_COMPRA" in nomes:
                        self.meses.update(re.findall(r"CALMONTH[^\"]*?\[(\d{6})\]", json.dumps(de.get("DynamicFilter") or {})))
                        if 0 < sub.get("RowTo", -1) < LIMITE: sub["RowTo"] = LIMITE; mudou = True
                if mudou: return route.continue_(post_data=json.dumps(j))
        except Exception: pass
        route.continue_()

    def colhe(self):
        """lê as respostas que chegaram desde a última vez; devolve quantas"""
        n = 0
        while self.resp:
            r = self.resp.pop(0); n += 1
            try:
                if r.request.method == "OPTIONS" or r.status != 200: continue
                if "/sap/fpa/services/" in r.url and not self.servico: self.servico = time.time()
                if not re.search(r"/GetResponse|/contentlib", r.url): continue
                j = r.json()
            except Exception: continue
            if "/contentlib" in r.url: self.logado = True; self.arquivos(j); continue
            for g in grades(j):
                try: t = tabela(g)
                except Exception: continue
                if t and t["medidas"] and (v := f"{t['n']} linhas · {', '.join(t['dims'])} · {', '.join(t['cols'])}"[:400]) not in self.vistas: self.vistas.append(v)
                k = t and qual(t)
                if k and (k not in self.tab or t["n"] >= self.tab[k]["n"]): self.tab[k] = t
        return n

    def arquivos(self, o):
        if isinstance(o, dict):
            if o.get("resourceId") and o.get("name") and str(o.get("resourceType", "")).upper() == "STORY": self.arqs[o["name"]] = (o["resourceId"], o.get("modifiedTime") or "")
            for v in o.values(): self.arquivos(v)
        elif isinstance(o, list):
            for v in o: self.arquivos(v)

    def espera(self, pronto, s, quieto=None):
        """colhe até pronto() ou até o tempo acabar; quieto = segundos sem resposta nova"""
        fim = time.time() + s; ult = time.time()
        while time.time() < fim:
            if self.colhe(): ult = time.time()
            if pronto(): return True
            if quieto and time.time() - ult > quieto: return False
            self.p.wait_for_timeout(400)
        return False

    # ---------- entrada ----------
    # a tela da Microsoft deixa campos escondidos (tamanho quase zero, transparentes) que o navegador considera visíveis
    REAL = """e=>{const b=e.getBoundingClientRect();if(b.width<24||b.height<10||e.closest('[aria-hidden=true]'))return false;for(let x=e;x;x=x.parentElement){const c=getComputedStyle(x);if(+c.opacity<.1||c.visibility==='hidden')return false}return true}"""

    def campo(self, *sels, icone=False):
        for f in self.p.frames:
            for s in sels:
                try:
                    for l in f.locator(s).all()[:4]:
                        if l.is_visible() and l.is_enabled() and (icone or l.evaluate(self.REAL)): return l
                except Exception: pass
        return None

    def texto(self):
        t = ""
        for f in self.p.frames:
            try: t += " " + f.locator("body").inner_text(timeout=1500)[:4000]
            except Exception: pass
        return nk(t)

    def aviso(self):
        """mensagem de erro da tela de entrada (só para decidir o motivo; não é impressa)"""
        a = self.campo("#passwordError", "#usernameError", "#i0118Error", "#i0116Error", "#idTD_Error", "[role=alert]", ".has-error", "[class*=errorMessage i]", "[class*=MessageError i]", ".ids-message--error")
        try: t = nk(a.inner_text()) if a else ""
        except Exception: return ""
        return t if re.search(r"incorret|incorrect|invalid|nao (encontr|exist|reconhec)|couldn t find|doesn t exist|not found|bloquead|locked|expir|venc|errad|wrong|falh|failed|authenticat", t) else ""

    MOTIVOS = {"53000": "a política exige um dispositivo em conformidade, gerenciado pela empresa", "53001": "a política exige um computador do domínio da empresa", "53002": "a política exige um aplicativo aprovado",
               "53003": "uma política de acesso condicional barrou, por exemplo pelo local ou pelo tipo de dispositivo", "53004": "a Microsoft considerou a entrada arriscada", "53011": "o usuário está bloqueado por risco",
               "530032": "uma política de segurança da empresa barrou", "530035": "os padrões de segurança da empresa barraram", "50105": "o usuário não está atribuído ao aplicativo do SAP", "50097": "é exigida a autenticação do dispositivo"}

    def codigo_ms(self):
        """código do motivo em "Mais detalhes" da tela de bloqueio da Microsoft (só o código sai no registro, nunca IP, conta ou identificadores)"""
        if l := self.campo("#MoreDetails", "#moreDetails", "a[id*=details i]"):
            try: l.click(timeout=4000); self.p.wait_for_timeout(1500)
            except Exception: pass
        m = re.search(r"(?:codigo (?:de |do )?erro|error code|aadsts) ?(\d{5,7})\b", self.texto()); c = m[1] if m else ""
        return c, self.MOTIVOS.get(c, "a tela não deu um motivo que eu conheça")

    def senhas(self): return [1 for f in self.p.frames for l in f.locator("input[type=password]").all()[:6] if l.is_visible() and l.evaluate(self.REAL)]

    def entra(self):
        diz("abrindo o SAP")
        try: self.p.goto(BASE + APP + "#/files&/f/favorites", wait_until="domcontentloaded", timeout=90000)
        except Exception as e: raise Falha("O endereço do SAP não abriu. Pode estar fora do ar.", passo="abrir o SAP") from e
        enviou = 0; usou = False; fim = time.time() + 150; visto = time.time()
        while time.time() < fim:
            self.colhe()
            senha = self.campo("input[type=password]"); app = self.p.url.startswith(BASE + APP)
            if not senha and app and (self.logado or self.servico and time.time() - self.servico > 30): self.logado = True; diz("entrou"); return
            t = self.texto() if (enviou or usou) else ""; av = self.aviso()
            if enviou and not senha:
                if re.search(r"nao pode acessar isso|nao e possivel acessar|nao atende aos criterios|can ?t (access|get to) (this|there)|cannot access|does not meet the criteria|acesso condicional|conditional access", t):
                    c, m = self.codigo_ms(); raise Falha(f"A senha foi aceita, mas a Microsoft bloqueou a entrada: {m} (código {c or 'não informado'}, às {datetime.datetime.now(FUSO):%H:%M:%S} de Brasília). A TI precisa liberar para o usuário do robô.", True, "entrada")
                if self.campo("input[name=otc]", "input[autocomplete=one-time-code]") or re.search(r"codigo de verificacao|verification code|authenticator|aprov\w+ (a |uma )?(solicitacao|entrada)|approve sign|two factor|dois fatores|segundo fator|enter code|insira o codigo|verifique sua identidade|verify your identity|otp\b", t):
                    raise Falha("A senha foi aceita, mas o SAP pediu código ou aprovação no celular. O robô não passa por essa etapa: a TI precisa liberar um usuário sem ela.", True, "entrada")
                if re.search(r"mais informacoes necessarias|more information required|proteger (a )?sua conta|keep your account secure", t):
                    raise Falha("A senha foi aceita, mas o SAP pediu para cadastrar uma verificação extra (celular). A TI precisa liberar o usuário do robô dessa etapa.", True, "entrada")
            if av:
                if re.search(r"bloquead|locked", av): raise Falha("O usuário está bloqueado no SAP. Peça o desbloqueio à TI.", True, "entrada")
                if re.search(r"expirou|expirada|expired|venc", av): raise Falha("A senha do SAP venceu. Troque no SAP e atualize o segredo SAP_SENHA.", True, "entrada")
                if enviou: raise Falha("O SAP respondeu que o usuário ou a senha está incorreto. Confira os segredos SAP_NAME e SAP_SENHA.", True, "entrada")
                if usou: raise Falha("O SAP não reconheceu o usuário. Confira o segredo SAP_NAME: normalmente é o e-mail completo.", True, "entrada")
            if enviou and len(self.senhas()) > 1: raise Falha("O SAP está pedindo uma senha nova. Troque no SAP e atualize o segredo SAP_SENHA.", True, "entrada")
            if senha:
                if enviou:                                   # a senha só é enviada UMA vez, para não bloquear o usuário
                    if time.time() - visto > 30: raise Falha("Enviei a senha, e a tela de entrada não avançou nem deu motivo. Confira os segredos SAP_NAME e SAP_SENHA.", True, "entrada")
                    self.p.wait_for_timeout(500); continue
                self.p.wait_for_timeout(800)                 # a tela troca com animação: espera assentar
                if not (senha := self.campo("input[type=password]")): continue
                u = self.campo(*USU)
                if u and not (u.input_value() or "").strip(): u.fill(USUARIO)
                senha.fill(SENHA); diz("tela da senha: enviando (uma única vez)"); self.manda(senha); enviou = 1; visto = time.time(); self.p.wait_for_timeout(2500); continue
            nao = enviou and self.campo("#idBtn_Back")                                                    # "Continuar conectado?" → não
            if nao and nk(nao.get_attribute("value") or nao.inner_text()) in ("nao", "no"): nao.click(); self.p.wait_for_timeout(1500); continue
            if not enviou and not usou and not app:
                u = self.campo(*USU)
                if u: u.fill(USUARIO); diz("tela do usuário: preenchida"); self.manda(u); usou = True; self.p.wait_for_timeout(2500); continue
            self.p.wait_for_timeout(600)
        raise Falha("Não consegui passar da tela de entrada do SAP. Ela pode ter mudado.", passo="entrada")

    def manda(self, l):
        b = self.campo("#idSIButton9", "#logOnFormSubmit", "button[type=submit]", "input[type=submit]")
        try: b.click(timeout=4000) if b else l.press("Enter")
        except Exception: l.press("Enter")

    # ---------- relatório ----------
    def abre(self, rota):
        self.p.goto("about:blank"); self.resp.clear(); self.p.goto(BASE + APP + rota, wait_until="domcontentloaded", timeout=90000)

    def acha(self, ref):
        alvo = lambda: sorted(((m, i) for n, (i, m) in self.arqs.items() if re.search(r"\bcpi\b", nk(n)) and ref in re.sub(r"\D", "", n) ), reverse=True)
        for rota in ["#/files&/f/favorites"] + ([f"#/files&/f/{PASTA}"] if PASTA else []):
            if not alvo(): self.abre(rota); self.espera(alvo, 45)
        if alvo(): diz(f"relatório CPI - {ref} encontrado"); return alvo()[0][1]
        if HISTORIA: diz("relatório não apareceu na lista; tentando o último código conhecido"); return HISTORIA
        raise Falha(f"Não achei o relatório “CPI - {ref}” no SAP. Se ele já existe, marque como favorito no usuário do robô.", passo="achar o relatório")

    def pagina(self):
        for f in self.p.frames:
            try:
                for t in f.locator("[class*=PageNavigator], [class*=Pagination], [class*=pagination]").all_inner_texts():
                    if m := re.search(r"(\d+)\s*/\s*(\d+)", t): return int(m[1]), int(m[2])
            except Exception: pass
        return None

    def seta(self, n):
        """reserva: se o endereço não levar à página, usa as setas"""
        for _ in range(12):
            at = self.pagina()
            if not at or at[0] == n or n > at[1]: return bool(at and at[0] == n)
            r = r"^(next|pr[oó]xim\w*.*|avan[cç]ar.*)$" if n > at[0] else r"^(previous|anterior.*|voltar.*)$"
            s = "next" if n > at[0] else "previous"
            b = self.campo(f'[aria-label="{s}" i]', f'[title="{s}" i]', f'[class*=agination] [class*={s} i]', icone=True)
            if not b:
                try: b = next((x for x in self.p.get_by_role("button", name=re.compile(r, re.I)).all() if x.is_visible()), None)
                except Exception: b = None
            if not b: return False
            b.click(); self.espera(lambda: (self.pagina() or at)[0] != at[0], 15)
        return False

    def le(self, hid):
        tem = lambda: all(k in self.tab for k in ("CPI", "SV", "VZ")); ultima = None
        for n in ORDEM:
            if tem() or (ultima and n > ultima): break
            antes = set(self.tab); self.abre(f"#/story2&/s2/{hid}/?mode=view&page={n}")
            self.espera(lambda: set(self.tab) != antes, 90, 35)
            at = self.pagina()
            if at:
                ultima = at[1]
                if at[0] != n and self.seta(n): self.espera(lambda: set(self.tab) != antes, 45, 15)
            self.espera(lambda: False, 6, 3)                # deixa chegar o resto da página
            diz(f"página {n}: " + (", ".join(sorted(set(self.tab) - antes)) or "nada que o portal use"))
        if falta := [r for k, r in (("CPI", "gerências"), ("SV", "supervisores"), ("VZ", "clientes em venda zero")) if k not in self.tab]:
            raise Falha("Não achei no relatório a tabela de " + " e de ".join(falta) + ". As páginas ou as colunas podem ter mudado.", passo="ler as páginas")

    def mapa(self):
        """ajuda a corrigir o robô se a tela mudar: só tipos de campo e nomes de coluna, nunca conteúdo"""
        if self.logado: return [f"página {self.pagina() or 'desconhecida'}, {len(self.arqs)} relatório(s) na lista"] + self.vistas[:40]
        L = []
        for f in self.p.frames[:6]:
            try:
                L += f.evaluate("""()=>{const v=e=>{const r=e.getBoundingClientRect();return r.width>23&&r.height>9},i=t=>{t=String(t||'');return t.includes('@')?'(…)':t.slice(0,40)},c=t=>{t=String(t||'').replace(/\\s+/g,' ').trim();return t.length>30||/[@\\d]{1}.*[@\\d]{3}/.test(t)?'(…)':t};
                  return [...document.querySelectorAll('input,button,[role=button],a')].filter(v).slice(0,40)
                    .map(e=>e.tagName.toLowerCase()+' '+c(e.type)+' id='+i(e.id)+' nome='+i(e.getAttribute('name'))+' texto='+c(e.tagName==='INPUT'?(/submit|button/.test(e.type)?e.value:e.placeholder):(e.getAttribute('aria-label')||e.textContent)))}""")
            except Exception: pass
        return L[:60]


# ============================ conferência e gravação ============================
def confere(S, ref, gcs, antes):
    outros = {m for m in S.meses if m != ref}
    if outros or not any(ref in re.sub(r"\D", "", n) for n in S.nomes):
        raise Falha(f"O relatório ainda está filtrado em outro mês ({', '.join(sorted(outros)) or 'nome diferente'}), e hoje é {ref}. Ajuste os filtros de data no SAP.", passo="mês do relatório")
    if not S.meses: diz("aviso: não consegui ler o filtro de mês; valeu o nome do relatório")
    vz = linhas_vz(S.tab["VZ"]); cpi, meta = linhas_cpi(S.tab["CPI"]); sup = linhas_sv(S.tab["SV"])
    if not vz or not cpi or not sup: raise Falha("Uma das tabelas veio vazia.", passo="conferência")
    fora = sorted({x["gc"] for x in vz + cpi + sup} - set(gcs)) if gcs else []
    if fora: raise Falha("Gerência que não existe no portal: " + ", ".join(fora) + ".", passo="conferência")
    q, qc, qs = sum(x["q"] for x in vz), sum(x["vz"] for x in cpi), sum(x["vz"] for x in sup)
    tol = max(15, qc * .03)
    if abs(q - qc) > tol: raise Falha(f"A lista de clientes soma {q} geladeiras em venda zero e o CPI mostra {qc}. A diferença é grande demais para gravar.", passo="conferência")
    if abs(qs - qc) > tol: raise Falha(f"Supervisores somam {qs} em venda zero e o CPI mostra {qc}. A diferença é grande demais para gravar.", passo="conferência")
    if antes and antes.get("clientes") and not .5 <= len(vz) / antes["clientes"] <= 1.6:
        raise Falha(f"São {len(vz)} clientes hoje, contra {antes['clientes']} na última lista deste mês. Confira no SAP antes de gravar.", passo="conferência")
    B = sum(x["base"] for x in cpi)
    diz(f"venda zero: {len(vz)} clientes, {q} geladeiras")
    diz(f"CPI: {len(cpi)} gerências, base {B}, venda zero {qc}, perdidas {sum(x['perdidas'] for x in cpi)}, CPI {100 * (1 - (qc + sum(x['perdidas'] for x in cpi)) / B):.2f}%")
    diz(f"supervisores: {len(sup)} supervisões, base {sum(x['base'] for x in sup)}, venda zero {qs}")
    return vz, cpi, meta, sup


def executa(gravar, forcar):
    d = hoje(); iso = d.isoformat(); ref = iso[:7].replace("-", "")
    if not USUARIO or not SENHA: raise Falha("Faltam os segredos SAP_NAME e SAP_SENHA no GitHub.", True, "configuração")
    if not BASE: raise Falha("Falta o segredo SAP_ENDERECO no GitHub: o link da pasta dos relatórios de CPI, começando com https://.", True, "configuração")
    gcs, antes = [], None
    if gravar:
        fez = {c["tipo"] for c in banco("GET", f"/rest/v1/gel_cargas?data=eq.{iso}&select=tipo") or []}
        if fez >= {"VZ", "CPI", "SV"} and not forcar: diz("a posição de hoje já está no portal; nada a fazer"); return None
        u = banco("GET", f"/rest/v1/gel_cargas?tipo=eq.VZ&data=gte.{iso[:8]}01&data=lt.{iso}&order=data.desc&limit=1&select=linhas") or []
        antes = {"clientes": u[0]["linhas"]} if u else None
    if gravar or os.environ.get("SUPABASE_SERVICE_KEY"): gcs = [x["gc"] for x in banco("GET", "/rest/v1/gerencias?select=gc") or []]
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        o = dict(headless=True, args=["--disable-dev-shm-usage", "--no-sandbox"])
        try: nav = pw.chromium.launch(channel=E("NAVEGADOR") or "chrome", **o)
        except Exception: nav = pw.chromium.launch(**o)
        pg = nav.new_context(locale="pt-BR", timezone_id="America/Sao_Paulo", viewport={"width": 1500, "height": 900}).new_page(); S = Sap(pg)
        try:
            S.entra(); S.le(S.acha(ref)); dados = confere(S, ref, gcs, antes)
        except Exception as e:
            if not isinstance(e, Falha): diz("erro inesperado:", type(e).__name__, str(e).split("\n")[0][:160]); e = Falha("O robô parou por um erro inesperado.", passo="execução")
            print("--- mapa da tela (sem dados), para corrigir o robô ---")
            for l in S.mapa(): print("  ", limpa(l))
            raise e
        finally: nav.close()
    vz, cpi, meta, sup = dados; res = {"clientes": len(vz), "geladeiras": sum(x["q"] for x in vz)}
    if not gravar: diz("TESTE: tudo conferido, nada foi gravado"); return res
    nome = f"Robô SAP · {datetime.datetime.now(FUSO):%d/%m %H:%M}"
    for fn, corpo in (("gel_carregar_sv", {"p_linhas": sup}), ("gel_carregar_cpi", {"p_linhas": cpi, "p_meta": meta}), ("gel_carregar_vz", {"p_linhas": vz})):
        r = banco("POST", "/rest/v1/rpc/" + fn, {"p_data": iso, "p_arquivo": nome, **corpo})
        if fn == "gel_carregar_vz": res["sairam"] = (r or {}).get("sairam", 0)
    diz("gravado no portal"); return res


def situacao(v):
    """mostra o andamento em Indicadores GDM → Carga diária"""
    try:
        if os.environ.get("GITHUB_RUN_ID"): v["link"] = f"https://github.com/{os.environ.get('GITHUB_REPOSITORY')}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        banco("POST", "/rest/v1/config?on_conflict=chave", {"chave": "gdm_robo", "valor": {**v, "quando": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}}, extra={"Prefer": "resolution=merge-duplicates,return=minimal"})
    except Exception: diz("aviso: não consegui registrar a situação no portal")


def email(assunto, msg):
    para = E("GDM_AVISO_EMAIL")
    if not para: return
    try:
        import publicar_supabase as P, html
        R = P._remetente()
        if not R: return
        r = R(); r.enviar(para, assunto, msg, "<p>" + html.escape(msg).replace("\n", "<br>") + "</p>"); r.fechar(); diz("aviso enviado por e-mail")
    except Exception as e: diz("aviso: o e-mail não saiu:", type(e).__name__)


def main():
    gravar = (sys.argv[1:] or ["teste"])[0] == "gravar"; auto = os.environ.get("GITHUB_EVENT_NAME") == "schedule"; ultima = E("ULTIMA_TENTATIVA") != "nao"
    try:
        if auto and ((banco("GET", "/rest/v1/config?chave=eq.gdm_robo&select=valor") or [{}])[0].get("valor") or {}).get("estado") == "bloqueado":
            diz("parado desde a última falha de entrada, para não bloquear o usuário do SAP. Corrija e rode à mão no modo gravar."); return 0
        r = executa(gravar, forcar=not auto)
        if gravar and r: situacao({"estado": "ok", "data": hoje().isoformat(), "msg": f"{r['clientes']} clientes, {r['geladeiras']} geladeiras em venda zero", **r})
        return 0
    except Falha as e:
        diz(f"NÃO GRAVOU ({e.passo}): {e}")
        novo = e.passo == "achar o relatório" and hoje().day <= 5                # relatório do mês ainda não criado: espera, sem alarme
        fim = (ultima or e.bloquear or not auto) and not (auto and novo)
        if gravar:
            situacao({"estado": "bloqueado" if e.bloquear else "erro" if fim else "aviso", "passo": e.passo, "msg": limpa(e), "data": hoje().isoformat()})
            if fim: email("Indicadores GDM: a carga de hoje não foi feita", f"O robô não atualizou os Indicadores GDM em {hoje():%d/%m/%Y}.\n\nMotivo: {limpa(e)}\n\nO portal continua com a última posição boa. Para atualizar hoje, exporte as três planilhas no SAP e solte em Indicadores GDM → Carga diária.")
        print(f"::{'error' if fim else 'warning'}::{limpa(e)}")
        return 1 if fim else 0


if __name__ == "__main__": sys.exit(main())
