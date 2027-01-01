import os
import time
import unicodedata
from uuid import uuid4
from datetime import timezone, timedelta
from datetime import date, datetime
from io import BytesIO
import streamlit as st
import pandas as pd
from supabase import create_client
from streamlit_autorefresh import st_autorefresh
from decimal import Decimal, ROUND_HALF_UP
from calendar import monthrange
from postgrest.exceptions import APIError
st.set_page_config(page_title="Finca Control 4.0", page_icon="🍌", layout="wide")
st.markdown("""
<style>
:root{
  color-scheme: light dark;
  --fc-bg:#f4f7f2;
  --fc-card:#ffffff;
  --fc-border:#e1e9df;
  --fc-text:#1b2b24;
  --fc-muted:#5b6b63;
}
@media (prefers-color-scheme: dark){
  :root{
    --fc-bg:#0f1a15;
    --fc-card:#1b2a23;
    --fc-border:#2d4136;
    --fc-text:#e8f3ec;
    --fc-muted:#a9bdb1;
  }
}
.stApp{background:var(--fc-bg)!important}
[data-testid="stSidebar"]{background:#173f35!important}
[data-testid="stSidebar"] *{color:#f4fff7!important}
[data-testid="stSidebar"] p{font-size:1.25rem!important}
[data-testid="stSidebar"] [data-testid="stButton"] button{zoom:0.95}
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p{font-size:1.09375rem!important}
[data-testid="stSidebar"] h2{font-size:2.1875rem!important}
[data-testid="stSidebar"] button[kind="secondary"]{background:#215446;border-color:#548071}
[data-testid="stSidebar"] button[kind="primary"]{background:#31795a;border-color:#99d6a8}
@media (min-width: 992px){
  [data-testid="stSidebar"][aria-expanded="true"]{min-width:393px!important;width:393px!important}
}
.hero{background:linear-gradient(120deg,#173f35,#287653);padding:22px 26px;border-radius:17px;color:white;margin-bottom:16px}
.hero h1{margin:0;color:white}
.hero p{margin:5px 0 0;color:#d9eee1}
div[data-testid="stMetric"]{
  background:var(--fc-card);
  border:1px solid var(--fc-border);
  padding:12px;border-radius:12px;
  color:var(--fc-text);
}
div[data-testid="stMetric"] label,
div[data-testid="stMetric"] [data-testid="stMetricLabel"]{color:var(--fc-muted)!important}
div[data-testid="stMetric"] [data-testid="stMetricValue"]{color:var(--fc-text)!important}
</style>
""", unsafe_allow_html=True)
URL=st.secrets.get("SUPABASE_URL",os.getenv("SUPABASE_URL",""))
KEY=st.secrets.get("SUPABASE_ANON_KEY",os.getenv("SUPABASE_ANON_KEY",""))
BUCKET="finca-comprobantes"
REFRESH_SECONDS=300   # actualización automática de la pantalla (5 minutos)
CACHE_TTL=240         # los datos se guardan en caché 4 min: menos consultas a Supabase
def money(v):
    try:return "$ "+f"{float(v):,.0f}".replace(",","X").replace(".",",").replace("X",".")
    except:return "$ 0"
def db():
    if not (URL and KEY): return None
    if "sb_client" not in st.session_state:
        st.session_state["sb_client"]=create_client(URL,KEY)
    return st.session_state["sb_client"]
def logout():
    st.session_state.clear()
    st.rerun()
def login():
    st.markdown('<div class="hero"><h1>🍌 FINCA CONTROL 4.0</h1><p>Administración agrícola y financiera compartida · COP</p></div>',unsafe_allow_html=True)
    st.subheader("Acceso de socios")
    with st.form("login"):
        email=st.text_input("Correo electrónico")
        password=st.text_input("Contraseña",type="password")
        go=st.form_submit_button("Ingresar",use_container_width=True)
    if go:
        try:
            r=supabase.auth.sign_in_with_password({"email":email,"password":password})
            st.session_state.update(access_token=r.session.access_token,refresh_token=r.session.refresh_token,
                                    user_email=r.user.email,user_id=str(r.user.id))
            st.rerun()
        except Exception: st.error("No se pudo iniciar sesión. Comprueba tus credenciales.")
    st.caption("Cada socio debe entrar con su propia cuenta.")
supabase=db()
if not supabase:
    st.error("Faltan SUPABASE_URL y SUPABASE_ANON_KEY en los Secrets del hosting."); st.stop()
if "access_token" not in st.session_state:
    login(); st.stop()
try:
    session=supabase.auth.get_session()
    if not session:
        supabase.auth.set_session(st.session_state["access_token"],st.session_state["refresh_token"])
        session=supabase.auth.get_session()
    if session and session.access_token:
        st.session_state["access_token"]=session.access_token
        st.session_state["refresh_token"]=session.refresh_token
    supabase.postgrest.auth(st.session_state["access_token"])
except Exception:
    logout()

@st.cache_resource
def versiones():
    # Solo señales de cambio compartidas. Las filas pertenecen a cada sesión.
    return {}

def invalidar(tabla):
    for nombre in (tabla, "audit_log"):
        versiones()[nombre] = uuid4().hex

def consultar(tabla):
    cache = st.session_state.setdefault("filas", {})
    marca = versiones().get(tabla)
    previo = cache.get(tabla)
    if previo and previo[0] == marca and time.time()-previo[1] < CACHE_TTL:
        return previo[2]
    filas = []
    orden = "id"
    try:
        # Orden estable y páginas sucesivas incluso si el servidor limita la respuesta.
        while True:
            inicio = len(filas)
            consulta = supabase.table(tabla).select("*", count="exact" if inicio==0 else None)
            try:
                lote = consulta.order(orden, desc=True).range(inicio, inicio+999).execute()
            except APIError as exc:
                if tabla=="audit_log" and orden=="id" and str(exc.code)=="42703":
                    orden="changed_at"
                    continue
                raise
            if inicio==0:
                total = lote.count
            bloque = lote.data or []
            filas.extend(bloque)
            if not bloque and total is not None and inicio<total:
                raise RuntimeError("Lectura incompleta")
            if not bloque or (total is None and len(bloque)<1000) or (total is not None and len(filas)>=total):
                break
    except Exception as exc:
        st.error(f"No se pudo consultar {tabla} ({getattr(exc,'code','conexión')}). Pulsa Actualizar ahora.")
        st.stop()
    cache[tabla]=(marca,time.time(),filas)
    return filas

def comprobar_doble(tabla, datos):
    anterior=st.session_state.get("ultima_alta")
    if anterior and anterior[:2]==(tabla,datos) and time.monotonic()-anterior[2]<4:
        st.warning("Ya se guardó este registro. Si necesitas otro idéntico, espera cuatro segundos.")
        st.stop()

def insert(table,data,identidad=None):
    firma = dict(data) if identidad is None else identidad
    comprobar_doble(table,firma)
    supabase.table(table).insert(dict(data,created_by=st.session_state["user_id"])).execute()
    st.session_state["ultima_alta"]=(table,firma,time.monotonic())
    invalidar(table)

SOCIOS={"STIVEN LOZADA":33.34,"JAVIER CORREA":33.33,"BRAYAN CARDENAS":33.33}
def frame(rows):
    return pd.DataFrame(rows) if rows else pd.DataFrame()
import math
import re

IMPORTE={"total","amount","unit_price","daily_rate","price","Total COP","Valor por jornal"}
MEDIDA={"days","quantity","min_stock","rejected","Jornales","Cantidad","hectares"}

def es_peso(col):
    return col in IMPORTE or col.endswith(" COP")

def compacto(valor):
    if pd.isna(valor):
        return ""
    return str(valor).removesuffix(".0").replace(".",",")

errores_cantidad=[]
def cantidad(etiqueta):
    entrada=st.text_input(etiqueta,value="0",help="Sin separador de miles. Puedes escribir 0,5 para indicar la mitad.").strip()
    if re.fullmatch(r"[0-9]+(?:[.,][0-9]+)?",entrada):
        valor=float(entrada.replace(",","."))
        if math.isfinite(valor):
            return valor
    errores_cantidad.append(etiqueta)
    return 0

def formato_editor(df):
    return {col:st.column_config.NumberColumn(format="%.0f") for col in df if es_peso(col)}

def tabla(df,**kwargs):
    vista=df.copy()
    for col in vista:
        if es_peso(col):
            vista[col]=vista[col].map(lambda v: None if pd.isna(v) else round(float(v)))
        elif col=="Participación %":
            vista[col]=vista[col].map(lambda v:f"{v:.2f} %".replace(".",","))
        elif col in MEDIDA:
            vista[col]=vista[col].map(compacto)
    st.dataframe(vista,column_config=formato_editor(vista),**kwargs)

def excel_bytes(sheets):
    out=BytesIO()
    with pd.ExcelWriter(out,engine="openpyxl") as writer:
        for name,rows in sheets.items():
            df=frame(rows)
            if df.empty: df=pd.DataFrame({"Información":["Sin registros"]})
            df.to_excel(writer,index=False,sheet_name=name[:31])
            for row in writer.sheets[name[:31]].iter_rows():
                for cell in row:
                    if cell.data_type=="f": cell.data_type="s"
            hoja=writer.sheets[name[:31]]
            for indice,col in enumerate(df,1):
                if es_peso(col):
                    for fila in range(2,len(df)+2):
                        hoja.cell(fila,indice).number_format="#,##0"
    return out.getvalue()
FECHAS=dict(expenses="spent_on",workers="work_date",contributions="contributed_on",
            sales="sale_date",harvests="harvest_date",receipts="doc_date",
            inventory="created_at",audit_log="changed_at")

def exportar(nombre, obtener):
    if st.button("Preparar Excel", key="excel_"+nombre):
        with st.spinner("Preparando el archivo completo…"):
            archivo=excel_bytes(obtener())
        st.download_button("Descargar Excel",archivo,nombre,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

def texto(valor):
    return "".join(c for c in unicodedata.normalize("NFD",str(valor).casefold())
                   if not unicodedata.combining(c))

def historial(filas,tabla):
    campo=FECHAS[tabla]
    filtro=""
    fechas=()
    if tabla in ("expenses","workers"):
        filtro=texto(st.text_input("Buscar trabajador, labor o socio" if tabla=="workers"
                                  else "Buscar gasto, proveedor o socio",key="buscar_"+tabla)).strip()
    if tabla!="inventory":
        fechas=st.date_input("Filtrar por fechas",value=[],key="fechas_"+tabla,
                             format="DD/MM/YYYY")
    if fechas:
        inicio,fin=str(fechas[0]),str(fechas[-1])
        filas=[r for r in filas if inicio<=str(r.get(campo) or "")[:10]<=fin]
    if filtro:
        filas=[r for r in filas if filtro in texto(" ".join(str(v) for v in r.values() if v))]
    if not filas:
        st.info("No hay resultados con esos filtros.")
        return []
    filas=sorted(filas,key=lambda r:(str(r.get(campo) or ""),str(r.get("created_at") or "")),reverse=True)
    paginas=(len(filas)+19)//20
    pagina=1
    if paginas>1:
        pagina=st.number_input("Página",1,paginas,1,step=1,key=f"pag_{tabla}_{filtro}_{fechas}_{paginas}")
    pos=(pagina-1)*20
    st.caption(f"{pos+1}–{min(pos+20,len(filas))} de {len(filas)} · Página {pagina} de {paginas}")
    return filas[pos:pos+20]

def mostrar(filas):
    vista=frame(filas).drop(columns=["id","created_at","created_by","updated_by","updated_at","storage_path"],errors="ignore")
    tabla(vista.rename(columns={"paid_by":"Pagado por","status":"Estado","worker":"Trabajador",
        "work_date":"Fecha","task":"Labor","days":"Jornales","daily_rate":"Valor por jornal",
        "total":"Total COP","description":"Descripción","spent_on":"Fecha","partner":"Socio",
        "amount":"Importe COP","product":"Producto","quantity":"Cantidad","category":"Categoría"}),
        use_container_width=True,hide_index=True)

HOY=datetime.now(timezone(timedelta(hours=-5))).date()
BANCOS=["Caja","Banco"]
PERSONAS=list(SOCIOS)
ss=st.session_state
def navegar(destino):
    ss["pagina"]=destino
    ss["cerrar_menu"]=True

def leer():
    try:
        actual=supabase.rpc("fc4_leer",{"revision":ss.get("revision",-1)}).execute().data
    except Exception:
        st.error("No se pudo leer Finca 4. Comprueba la conexión, la migración finca4.sql y tu acceso en finca4.miembros.")
        st.stop()
    if "filas" in actual:
        ss["libro"]=actual["filas"]
        ss["revision"]=actual["revision"]
    return actual["admin"]

adm=leer()
rev=ss["revision"]
# La revisión visible al enviar el formulario impide operar sobre un saldo que ya cambió.
vista_previa=ss.get("vista",rev)
ss["vista"]=rev
def guardar(tipo,fecha,concepto,monto=0,cuenta="",origen=None,corte=None,**datos):
    if not concepto.strip() or errores_cantidad:
        st.error("Completa el concepto y revisa las cantidades.")
        st.stop()
    if vista_previa!=rev:
        st.warning("Otro usuario modificó el registro. Revisa los datos actualizados antes de volver a enviar.")
        st.stop()
    p=dict(tipo=tipo,fecha=str(fecha),concepto=concepto.strip(),monto=int(monto),cuenta=cuenta,origen=origen,corte=corte,datos=datos)
    comprobar_doble("v4",p)
    if ss.get("peticion")!=p:
        ss["peticion"]=p
        ss["token"]=str(uuid4())
    try:
        supabase.rpc("fc4_guardar",dict(p=p,revision=rev,token=ss["token"])).execute()
    except APIError as exc:
        st.error(exc.message if exc.code=="P0001" else f"No se guardó. Revisa el registro y sus referencias ({exc.code}).")
        st.stop()
    except Exception:
        st.warning("Respuesta sin confirmar. Actualiza y revisa Auditoría antes de repetir la operación.")
        st.stop()
    ss.pop("peticion",None)
    ss["ultima_alta"]=("v4",p,time.monotonic())
    ss["aviso"]="Movimiento registrado en el historial."
    st.rerun()

grupos={"Resumen":["Dashboard"],"Operaciones":["Gastos y compras","Trabajadores y jornales","Ingresos y ventas","Facturas y recibos","Inventario"],
        "Producción":["Lotes y ciclos","Cosechas","Asignación de costes"],
        "Socios":["Inversión y balances","Liquidaciones"],
        "Tesorería":["Caja y bancos","Cobros y pagos"],
        "Informes":["Estado de resultados","Flujo de caja","Rentabilidad agrícola","Exportaciones"],
        "Control":["Gestión de registros","Auditoría"]+(["Administración"] if adm else [])}
page=ss.get("pagina","Dashboard")
if page not in sum(grupos.values(),[]): page="Dashboard"
with st.sidebar:
    st.markdown("## 🍌 FINCA CONTROL")
    st.caption("Plátano macho · Colombia · COP")
    for titulo,secciones in grupos.items():
        with st.expander(titulo,expanded=page in secciones):
            for destino in secciones:
                st.button(destino,key="nav_"+destino,on_click=navegar,args=(destino,),
                          type="primary" if page==destino else "secondary",use_container_width=True)
    st.caption(ss["user_email"])
    st.caption(f"Consulta · {datetime.now(timezone(timedelta(hours=-5))):%H:%M} Colombia")
    if st.button("Actualizar ahora"):
        ss.pop("filas",None)
        ss.pop("revision",None)
        st.rerun()
    if st.button("Cerrar sesión"): logout()

if st.session_state.pop("cerrar_menu",False):
    import streamlit.components.v1 as components
    components.html("""
    <script>
    const doc=window.parent.document;
    const bar=doc.querySelector('[data-testid="stSidebar"][aria-expanded="true"]');
    const closeButton=bar?.querySelector('[data-testid="stSidebarCollapseButton"] button,button[data-testid="stSidebarCollapseButton"],button[aria-label="Close sidebar"],button[aria-label="Collapse sidebar"]');
    closeButton?.click();
    doc.querySelector('[data-testid="stMain"],section.main')?.scrollTo(0,0);
    </script>""",height=0)
st.markdown(f'<div class="hero"><h1>{page}</h1><p>Finca Control 4.0 · Plátano macho · COP</p></div>',unsafe_allow_html=True)
if ss.get("aviso"): st.success(ss.pop("aviso"))
if page in ("Dashboard","Inversión y balances","Auditoría"):
    st_autorefresh(interval=300000,key="reloj")
libro=ss["libro"]
anulados={r["origen"] for r in libro if r["tipo"]=="Anular"}
activos=[dict(r) for r in libro if r["id"] not in anulados and r["tipo"]!="Anular"]
por_id={r["id"]:r for r in activos}
def buscar(*tipos):
    return [r for r in activos if r["tipo"] in tipos]
def suma(filas):
    return sum(r["monto"] for r in filas)
def etiqueta(i):
    if i is None:return "Sin asignar"
    r=por_id[i]
    return f"#{i} · {r['fecha']} · {r['tipo']} · {r['concepto']}"+(f" · {money(r['monto'])}" if r["monto"] else "")
def elegir(titulo,filas,opcional=False,key=None):
    opciones=([None] if opcional else [])+[r["id"] for r in reversed(filas)]
    if not opciones:
        st.caption("Primero crea el registro necesario para "+titulo.lower()+".")
        return None
    return st.selectbox(titulo,opciones,format_func=lambda x: ("Todos" if x is None and page in ("Estado de resultados","Flujo de caja","Rentabilidad agrícola") else etiqueta(x)),key=key)
def fecha(titulo="Fecha"):
    return st.date_input(titulo,HOY,max_value=HOY,format="DD/MM/YYYY")
def pesos(titulo="Importe COP",valor=0):
    return st.number_input(titulo,min_value=0,value=int(valor),step=1,format="%d")
def lista(filas,clave):
    if not filas:
        st.caption("Sin movimientos.")
        return
    paginas=(len(filas)+19)//20
    i=st.number_input("Página",1,paginas,1,key="p_"+clave+str(paginas)) if paginas>1 else 1
    st.dataframe(pd.DataFrame(filas[(i-1)*20:i*20]),hide_index=True,use_container_width=True)
    st.caption(f"{len(filas)} registros · Página {i} de {paginas}")
def resumen(r):
    return {"Nº":r["id"],"Fecha":r["fecha"],"Movimiento":r["tipo"],"Concepto":r["concepto"],
            "COP":r["monto"],"Cuenta":r["cuenta"],"Socio":r["datos"].get("socio",""),
            "Documento":str(r["origen"] or ""),"Cosecha":str(r.get("corte") or "")}
def historial4(filas,clave):
    with st.expander("Buscar y filtrar"):
        q=texto(st.text_input("Nombre, concepto o número",key="q_"+clave)).strip()
        fechas=st.date_input("Fechas",value=[],key="f_"+clave,format="DD/MM/YYYY")
    orden=sorted(filas,key=lambda r:(r["fecha"],r["id"]),reverse=True)
    lista([resumen(r) for r in orden if (not q or q in texto(r)) and
           (not fechas or str(fechas[0])<=r["fecha"]<=str(fechas[-1]))],clave)

for r in buscar("Asignar"):
    base=por_id[r["origen"]]
    if base["tipo"]=="Cosecha":base["origen"]=r["datos"]["ciclo"]
    else:base["corte"]=r["corte"]
cortes=buscar("Cosecha")
for r in cortes:r["corte"]=r["id"]
for r in buscar("Pago","Cobro","Consumo"):
    padre=por_id[r["origen"]]
    if r["tipo"]!="Consumo" or not r["corte"]:r["corte"]=padre["corte"]
    padre["aplicado_"+r["tipo"]]=padre.get("aplicado_"+r["tipo"],0)+r["monto"]
def pendiente(r):
    return r["monto"]-r.get("aplicado_Pago",0)-r.get("aplicado_Cobro",0)
def es_activo(r):
    return r["tipo"]=="Gasto" and r["datos"].get("tratamiento") in ("Equipo","Existencias")
documentos=buscar("Gasto","Jornal","Venta")
abiertos=[r for r in documentos if pendiente(r)>0]
deuda=sum(pendiente(r) for r in abiertos if r["tipo"]!="Venta")
cartera=sum(pendiente(r) for r in abiertos if r["tipo"]=="Venta")
def resultado(r):
    if r["tipo"]=="Venta":return r["monto"]
    if r["tipo"] in ("Consumo","Gasto","Jornal") and not es_activo(r):return -r["monto"]
    return 0
def flujo(r,cuenta=None):
    if r["cuenta"] not in BANCOS:return 0
    if r["tipo"]=="Traslado":
        return 0 if not cuenta else (-r["monto"] if r["cuenta"]==cuenta else r["monto"])
    if cuenta and r["cuenta"]!=cuenta:return 0
    if r["tipo"] in ("Apertura","Cobro"):return r["monto"]
    return -r["monto"] if r["tipo"] in ("Pago","Capital","Utilidad") else 0
saldo={a:sum(flujo(r,a) for r in activos) for a in BANCOS}
reserva=next((r["monto"] for r in reversed(buscar("Reserva"))),0)
efectivo=sum(saldo.values())
disponible=max(0,efectivo-deuda-reserva)
beneficio=sum(map(resultado,activos))
sin_repartir=beneficio-suma(buscar("Utilidad"))
def distribuir(total,pesos):
    divisor=sum(pesos)
    if not divisor:return [0]*len(pesos)
    valores=[total*p//divisor for p in pesos]
    orden=sorted(range(len(pesos)),key=lambda i:-(total*pesos[i]%divisor))
    for i in orden[:total-sum(valores)]:valores[i]+=1
    return valores

socios=[]
for nombre in PERSONAS:
    pagos=[r for r in buscar("Pago") if r["cuenta"]==nombre]
    jornales=sum(r["monto"] for r in pagos if por_id[r["origen"]]["tipo"]=="Jornal")
    devuelto=sum(r["monto"] for r in buscar("Capital") if r["datos"]["socio"]==nombre)
    ganado=sum(r["monto"] for r in buscar("Utilidad") if r["datos"]["socio"]==nombre)
    socios.append({"Socio":nombre,"Gastos":suma(pagos)-jornales,"Jornales":jornales,"Invertido":suma(pagos),
                   "Recuperado":devuelto,"Pendiente":suma(pagos)-devuelto,"Ganancias":ganado})
netos=[r["Pendiente"] for r in socios]
capital=sum(netos)
def comparacion():
    objetivo=distribuir(capital,[1,1,1])
    for i,r in enumerate(socios):
        dif=r["Pendiente"]-objetivo[i]
        r["Frente al promedio"]=dif
        r["Estado"]="Igualado" if abs(dif)<=1 else ("Adelantado" if dif>0 else "Atrasado")
    st.dataframe(pd.DataFrame(socios),hide_index=True,use_container_width=True)
    st.caption("Comparación en pesos del capital que cada socio mantiene en la finca, después de las devoluciones. El reparto de utilidades se calcula aparte.")
    if max(netos)-min(netos)>1:
        st.info("Próximo pago sugerido para equilibrar la inversión · "+" o ".join(PERSONAS[i] for i,v in enumerate(netos) if v==min(netos)))
def metricas(pares):
    for i,(titulo,monto) in enumerate(pares):
        if i%3==0:cols=st.columns(3)
        cols[i%3].metric(titulo,money(monto))
def kilos(r):
    d=r["datos"]
    return float(d.get("quantity") or 0)*{"kg":1,"toneladas":1000}.get(d.get("unit"),0)
def superficie():
    config=consultar("farm_config")
    return float(config[0]["hectares"]) if config else 4.0
def alertas():
    if not buscar("Conciliar"):st.warning("Revisa los registros importados en Administración antes de repartir dinero.")
    if min(saldo.values())<0:st.error("Hay un saldo negativo. Comprueba aperturas y cobros antiguos.")
    if deuda:st.warning("Pagos pendientes por "+money(deuda)+". Consulta Cobros y pagos.")
    vencidos=[r for r in abiertos if (r["datos"].get("vence") or "9999")<str(HOY)]
    if vencidos:st.warning(f"{len(vencidos)} documentos vencidos.")
    sin=[r for r in documentos if not r["corte"]]
    if sin:st.caption(f"{len(sin)} documentos sin cosecha. Se incluyen en los totales de la finca.")
    if any(r["legado"] and r["tipo"]!="Venta" for r in abiertos):
        st.warning("Hay gastos o jornales antiguos sin pago identificado. Verifica quién pagó antes de registrarlos.")
if page=="Dashboard":
    metricas([("Inversión histórica",sum(r["Invertido"] for r in socios)),("Capital por devolver",capital),
              ("Dinero en caja y banco",efectivo),("Ventas",suma(buscar("Venta"))),("Resultado operativo",beneficio),
              ("Por cobrar",cartera),("Obligaciones",deuda),("Reserva",reserva),("Libre tras obligaciones",disponible)])
    alertas()
    st.subheader("Evolución mensual")
    serie={}
    for mov in activos:
        mes=mov["fecha"][:7]
        grupo=serie.setdefault(mes,{"Ventas":0,"Costes":0,"Flujo neto":0})
        grupo["Ventas"]+=max(0,resultado(mov))
        grupo["Costes"]-=min(0,resultado(mov))
        grupo["Flujo neto"]+=flujo(mov)
    st.bar_chart(pd.DataFrame.from_dict(serie,orient="index").sort_index().tail(12),stack=False)
    st.subheader("Posición de los socios")
    comparacion()
    ha=superficie()
    kg=sum(map(kilos,cortes))
    st.write(f"**{ha:g} ha** · {kg:g} kg registrados · {kg/ha:g} kg/ha" if ha else "Configura la superficie")
    st.caption("Los racimos y cajas sin peso conocido se excluyen del indicador en kg.")
    low=[i["product"] for i in consultar("inventory") if float(i.get("quantity") or 0)<=float(i.get("min_stock") or 0)]
    if low:st.warning("Stock bajo · "+", ".join(low))
    st.subheader("Últimos movimientos")
    lista([resumen(r) for r in reversed(activos[-10:])],"inicio")
elif page=="Inversión y balances":
    comparacion()
    socio=st.selectbox("Cuenta individual",PERSONAS)
    st.write("Participación en utilidades",str(SOCIOS[socio]).replace(".",",")+" %")
    historial4([r for r in activos if r["cuenta"]==socio or (r["tipo"] in ("Capital","Utilidad") and r["datos"].get("socio")==socio)],"socio")
elif page in ("Gastos y compras","Trabajadores y jornales","Ingresos y ventas"):
    tipo={"Gastos y compras":"Gasto","Trabajadores y jornales":"Jornal","Ingresos y ventas":"Venta"}[page]
    venta=tipo=="Venta"
    st.caption("Registra el documento una sola vez. Para pagos parciales elige Pendiente y luego abre Cobros y pagos.")
    with st.form("alta_"+tipo):
        f=fecha()
        concepto=st.text_input({"Gasto":"Descripción","Jornal":"Trabajador","Venta":"Comprador"}[tipo])
        detalle=st.text_input({"Gasto":"Proveedor","Jornal":"Labor","Venta":"Producto"}[tipo])
        categoria=st.selectbox("Categoría",["Fertilizantes","Semillas","Agroquímicos","Transporte","Riego","Herramientas","Mantenimiento","Otros"]) if tipo=="Gasto" else tipo
        trato=st.selectbox("Tratamiento",["Coste directo","Existencias","Equipo"],help="Existencias y equipos solo afectan al resultado al reconocer consumo o depreciación.") if tipo=="Gasto" else "Coste directo"
        cantidad_doc=cantidad("Jornales" if tipo=="Jornal" else "Cantidad")
        unidad="jornales" if tipo=="Jornal" else st.selectbox("Unidad",["kg","toneladas","racimos","cajas","unidad","litros","sacos","servicio"])
        precio=pesos("Precio unitario COP")
        cuenta=st.selectbox("Cobrado en" if venta else "Pagado por",[""]+([] if venta else PERSONAS)+BANCOS,format_func=lambda x:x or "Pendiente")
        vence=st.date_input("Vencimiento opcional",value=None)
        corte=elegir("Cosecha",cortes,True)
        nota=st.text_input("Referencia o notas")
        if st.form_submit_button("Registrar "+tipo.lower()):
            total=int((Decimal(str(cantidad_doc))*precio).quantize(Decimal(1),rounding=ROUND_HALF_UP))
            guardar(tipo,f,concepto,total,cuenta,corte=corte,quantity=cantidad_doc,unit=unidad,unit_price=precio,
                    detalle=detalle,category=categoria,tratamiento=trato,vence=str(vence) if vence else None,nota=nota)
    st.metric("Pendiente",money(sum(pendiente(r) for r in buscar(tipo))))
    estado=st.selectbox("Estado",["Todos","Pendientes","Saldados"])
    docs=[r for r in buscar(tipo) if estado=="Todos" or (pendiente(r)>0)==(estado=="Pendientes")]
    historial4(docs,tipo)
    if docs:
        i=elegir("Consultar pagos y detalles",docs)
        st.write("Saldo pendiente",money(pendiente(por_id[i])))
        st.json(por_id[i]["datos"],expanded=False)
        lista([resumen(r) for r in buscar("Pago","Cobro") if r["origen"]==i],"detalle")
elif page=="Cobros y pagos":
    metricas([("Por cobrar",cartera),("Por pagar",deuda)])
    clase=st.radio("Documento",["Venta","Gasto","Jornal"],horizontal=True)
    opciones=[r for r in abiertos if r["tipo"]==clase]
    if opciones:
        lista([{"Nº":r["id"],"Concepto":r["concepto"],"Pendiente":pendiente(r),"Vence":r["datos"].get("vence")} for r in opciones],"cartera")
        i=elegir("Documento pendiente",opciones)
        with st.form(f"pagar{i}"):
            f=fecha("Fecha real de pago o cobro")
            a=st.selectbox("Cuenta" if clase=="Venta" else "Pagador",BANCOS if clase=="Venta" else PERSONAS+BANCOS,index=None)
            m=pesos(valor=pendiente(por_id[i]))
            ref=st.text_input("Referencia")
            if st.form_submit_button("Confirmar movimiento"):
                if not a:st.error("Selecciona la cuenta o el pagador.")
                else:guardar("Cobro" if clase=="Venta" else "Pago",f,por_id[i]["concepto"],m,a,i,referencia=ref)
    else:st.info("No quedan documentos pendientes de este tipo.")
    historial4(buscar("Pago","Cobro"),"mov")
elif page=="Liquidaciones":
    metricas([("Por devolver",capital),("Libre tras reserva y deudas",disponible),("Resultado menos repartos",sin_repartir)])
    if not buscar("Conciliar"):st.warning("El administrador debe conciliar los datos históricos antes de confirmar.")
    tipo="Capital" if capital else "Utilidad"
    pesos_lote=netos if capital else [3334,3333,3333]
    st.subheader("Devolución proporcional" if capital else "Distribución de ganancias")
    st.caption("Primero se devuelve el capital pendiente de toda la finca. Los porcentajes de ganancias son 33,34 %, 33,33 % y 33,33 %. El ajuste de pesos se hace por restos mayores.")
    cuenta=st.selectbox("Pagar desde",BANCOS)
    maximo=max(0,min(disponible,saldo[cuenta],capital if capital else sin_repartir))
    st.write("Máximo para esta operación",money(maximo))
    monto=pesos("Importe a simular",maximo)
    partes=distribuir(monto,pesos_lote)
    st.dataframe(pd.DataFrame({"Socio":PERSONAS,"Por recibir COP":partes,"Capital después":[n-v if capital else n for n,v in zip(netos,partes)]}),hide_index=True)
    if monto>maximo:st.warning("La simulación supera el límite. No se puede confirmar.")
    if adm:
        corte=elegir("Cosecha de referencia (el cálculo es global)",cortes,True)
        referencia=st.text_input("Método y comprobante de la entrega")
        seguro=st.checkbox("Confirmo que se entregaron los importes de la tabla",key=f"ok{rev}_{cuenta}_{monto}_{corte}")
        if st.button("Registrar liquidación",disabled=not (seguro and referencia.strip() and 0<monto<=maximo and buscar("Conciliar"))):
            guardar(tipo,HOY,referencia,monto,cuenta,corte=corte)
    else:st.info("Puedes simular. Solo un administrador registra pagos.")
    st.caption("La aplicación registra las entregas. No realiza transferencias bancarias.")
    historial4(buscar("Capital","Utilidad"),"repartos")
elif page=="Caja y bancos":
    metricas([("Caja",saldo["Caja"]),("Banco",saldo["Banco"]),("Reserva vigente",reserva)])
    if adm:
        t=st.radio("Operación",["Reserva","Apertura","Traslado"],horizontal=True)
        st.caption({"Reserva":"Fija el nuevo saldo reservado. No genera una salida.","Apertura":"Solo una por cuenta. Introduce el saldo anterior al primer movimiento importado, no las ventas ni los aportes ya contabilizados.","Traslado":"El dinero pasa a la otra cuenta sin afectar el resultado."}[t])
        with st.form(t):
            a=st.selectbox("Cuenta de origen",BANCOS) if t!="Reserva" else ""
            f=fecha() if t!="Reserva" else HOY
            m=pesos()
            c=st.text_input("Justificación y referencia")
            if st.form_submit_button("Confirmar"):guardar(t,f,c,m,a)
    historial4([r for r in activos if r["cuenta"] in BANCOS or r["tipo"]=="Reserva"],"caja")
elif page=="Lotes y ciclos":
    t=st.radio("Nuevo registro",["Lote","Ciclo"],horizontal=True)
    with st.form(t):
        f=fecha("Fecha de inicio")
        nombre=st.text_input("Nombre")
        lote=elegir("Lote",buscar("Lote")) if t=="Ciclo" else None
        area=cantidad("Hectáreas del lote") if t=="Lote" else 0
        if st.form_submit_button("Guardar",disabled=t=="Ciclo" and not lote):
            guardar(t,f,nombre,origen=lote,quantity=area)
    historial4(buscar("Lote","Ciclo"),"lotes")
elif page=="Cosechas":
    with st.form("corte"):
        ciclo=elegir("Ciclo productivo",buscar("Ciclo"))
        f=fecha("Fecha de corte")
        nombre=st.text_input("Nombre del corte")
        q=cantidad("Cantidad comercial")
        u=st.selectbox("Unidad",["kg","toneladas","racimos","cajas"])
        rechazo=cantidad("Descarte en la misma unidad")
        calidad=st.selectbox("Calidad",["Primera","Segunda","Tercera","Mixta"])
        if st.form_submit_button("Guardar corte",disabled=not ciclo):guardar("Cosecha",f,nombre,origen=ciclo,quantity=q,unit=u,rejected=rechazo,quality=calidad)
    lista([{"Nº":r["id"],"Fecha":r["fecha"],"Corte":r["concepto"],"Ciclo":etiqueta(r["origen"]),
            "Cantidad":r["datos"].get("quantity"),"Unidad":r["datos"].get("unit"),"Descarte":r["datos"].get("rejected")} for r in reversed(cortes)],"cortes")
elif page=="Asignación de costes":
    st.caption("Una asignación nueva sustituye la anterior. Divide las compras compartidas en líneas cuyo total coincida con la factura. Los consumos de existencias y equipos pueden distribuirse en varios cortes.")
    if adm:
        t=st.selectbox("Vincular",["Gasto","Jornal","Venta","Consumo","Cosecha"])
        i=elegir("Registro",buscar(t))
        destino=elegir("Ciclo" if t=="Cosecha" else "Cosecha",buscar("Ciclo") if t=="Cosecha" else cortes)
        if st.button("Vincular",disabled=not(i and destino)):
            guardar("Asignar",HOY,"Asignación manual",origen=i,corte=destino if t!="Cosecha" else None,ciclo=destino if t=="Cosecha" else None)
        st.subheader("Consumo de existencias o depreciación de equipo")
        fondos=[r for r in buscar("Gasto") if es_activo(r) and r["monto"]>r.get("aplicado_Consumo",0)]
        if fondos:
            j=elegir("Compra",fondos)
            doc=por_id[j]
            st.write("Pendiente de reconocer",money(doc["monto"]-doc.get("aplicado_Consumo",0)))
            with st.form("uso"):
                f=fecha()
                m=pesos()
                h=elegir("Cosecha de destino",cortes,True)
                if st.form_submit_button("Reconocer coste"):guardar("Consumo",f,doc["concepto"],m,origen=j,corte=h)
    historial4(documentos+buscar("Consumo"),"asignacion")
elif page in ("Estado de resultados","Flujo de caja","Rentabilidad agrícola"):
    periodo=st.radio("Periodo",["Mes","Año","Fechas","Histórico"],horizontal=True)
    inicio,fin="0001-01-01","9999-12-31"
    if periodo in ("Mes","Año"):
        anio=st.number_input("Año",1900,HOY.year,HOY.year)
        if periodo=="Mes":
            mes=st.selectbox("Mes",range(1,13),index=HOY.month-1)
            inicio,fin=str(date(anio,mes,1)),str(date(anio,mes,monthrange(anio,mes)[1]))
        else:inicio,fin=f"{anio}-01-01",f"{anio}-12-31"
    if periodo=="Fechas":
        inicio,fin=str(fecha("Desde")),str(fecha("Hasta"))
        if inicio>fin:st.error("Revisa las fechas.");st.stop()
    lote=elegir("Lote",buscar("Lote"),True)
    ciclos=[r for r in buscar("Ciclo") if not lote or r["origen"]==lote]
    ciclo=elegir("Ciclo",ciclos,True)
    grupo=[r for r in cortes if (not lote or r["origen"] in [v["id"] for v in ciclos]) and (not ciclo or r["origen"]==ciclo)]
    corte=elegir("Cosecha",grupo,True)
    filtro=bool(lote or ciclo or corte)
    ids={r["id"] for r in grupo if not corte or r["id"]==corte}
    if filtro:st.caption("Solo movimientos vinculados. Para analizar un corte completo, selecciona Histórico. Los gastos generales sin asignar quedan fuera.")
    base=[r for r in activos if not filtro or r["corte"] in ids]
    filas=[r for r in base if inicio<=r["fecha"]<=fin]
    ventas=sum(r["monto"] for r in filas if r["tipo"]=="Venta")
    gasto=-sum(min(0,resultado(r)) for r in filas)
    neto=ventas-gasto
    filas.sort(key=lambda r:(r["fecha"],r["id"]))
    if page=="Flujo de caja":
        banco=st.selectbox("Cuenta",["Consolidado"]+BANCOS)
        cuenta=None if banco=="Consolidado" else banco
        previo=sum(flujo(r,cuenta) for r in base if r["fecha"]<inicio)
        items=[{**resumen(r),"Flujo COP":flujo(r,cuenta)} for r in filas if flujo(r,cuenta)]
        cambio=sum(x["Flujo COP"] for x in items)
        metricas([("Acumulado inicial" if filtro else "Saldo inicial",previo),("Flujo neto",cambio),("Acumulado final" if filtro else "Saldo final",previo+cambio)])
        st.caption("Se incluyen cobros y pagos de tesorería en su fecha real. Los pagos personales no mueven la caja. Un filtro agrícola muestra el flujo atribuible al cultivo seleccionado.")
        if items:st.dataframe(pd.DataFrame(items).groupby("Movimiento")["Flujo COP"].sum())
    else:
        metricas([("Ventas",ventas),("Costes y gastos",gasto),("Resultado operativo",neto)])
        items=[{**resumen(r),"Categoría":r["datos"].get("category") or r["tipo"],"Resultado COP":resultado(r)} for r in filas if resultado(r)]
        if items:
            df=pd.DataFrame(items)
            st.dataframe(df.groupby("Categoría")["Resultado COP"].sum())
            st.bar_chart(df.groupby(df["Fecha"].str[:7])["Resultado COP"].sum())
        if ventas:st.metric("Margen operativo",f"{100*neto/ventas:.2f} %")
        st.caption("Informe de gestión por fecha de operación. Incluye jornales devengados y consumo reconocido. No vuelve a restar devoluciones ni repartos.")
        if page=="Rentabilidad agrícola":
            areas={por_id[x["origen"]]["origen"] for x in grupo if x["id"] in ids and x["origen"]}
            ha=float(por_id[lote]["datos"]["quantity"]) if lote else sum(float(por_id[i]["datos"]["quantity"]) for i in areas) if filtro else superficie()
            if ha:metricas([("Coste por ha",gasto/ha),("Resultado por ha",neto/ha)])
            cosechadas=[r for r in filas if r["tipo"]=="Cosecha"]
            kg=sum(map(kilos,cosechadas))
            vendidas=[r for r in filas if r["tipo"]=="Venta"]
            vkg=sum(map(kilos,vendidas))
            if kg and all(kilos(r)>0 for r in cosechadas):
                st.metric("Producción comercial (kg)",f"{kg:g}")
                if ha:st.metric("kg por hectárea",f"{kg/ha:g}")
                st.metric("Coste por kg producido",money(gasto/kg))
            else:st.info("Para calcular costes por kg se requieren pesos de todos los cortes seleccionados.")
            if vkg and all(kilos(r)>0 for r in vendidas):st.metric("Precio medio por kg vendido",money(ventas/vkg))
            if kg and vkg==kg and all(kilos(r)>0 for r in cosechadas+vendidas):st.metric("Resultado por kg",money(neto/kg))
    lista(items,"informe")
    exportar("informe_finca.xlsx",lambda:{"Detalle":items,"Resumen":[{"Desde":inicio,"Hasta":fin,**({"Inicial":previo,"Flujo":cambio,"Final":previo+cambio} if page=="Flujo de caja" else {"Ventas":ventas,"Costes":gasto,"Resultado":neto})}]})
elif page=="Exportaciones":
    st.caption("Incluye el historial financiero completo, anulaciones y registros auxiliares. Los archivos adjuntos siguen en Storage.")
    exportar("finca_control.xlsx",lambda:{"Socios":socios,"Libro":libro,"Operaciones":[resumen(r) for r in activos],
        "Saldos":[saldo],"Documentos pendientes":[{**resumen(r),"Pendiente":pendiente(r)} for r in abiertos],
        **{t:consultar(t) for t in ("receipts","inventory","contributions","audit_log","farm_config")}})
elif page=="Gestión de registros":
    st.info("Para corregir un importe, anula primero sus pagos y luego el documento. Registra el correcto una vez. Una liquidación se anula en bloque.")
    historial4(activos,"gestion")
    if adm:
        opciones=[r for r in activos if r["tipo"] not in ("Inicio","Lote","Ciclo","Cosecha","Cierre")]
        i=elegir("Movimiento para anular",opciones)
        if i:
            st.json(por_id[i],expanded=False)
            motivo=st.text_input("Motivo de anulación")
            confirmar=st.checkbox("Confirmo la anulación",key=f"anula{i}_{rev}")
            if st.button("Anular",disabled=not confirmar):guardar("Anular",HOY,motivo,origen=i)
elif page=="Auditoría":
    lista([{**resumen(r),"Estado":"Anulado" if r["id"] in anulados else "Registrado","Autor":r["autor"],"Hora":r["creado"]} for r in reversed(libro)],"audit")
    i=st.selectbox("Consultar registro completo",[r["id"] for r in reversed(libro)])
    st.json(next(r for r in libro if r["id"]==i))
    if st.checkbox("Mostrar auditoría anterior y auxiliar"):lista(consultar("audit_log"),"anterior")
elif page=="Administración" and adm:
    st.write("Superficie actual",superficie(),"ha")
    area=st.number_input("Hectáreas",min_value=0.1,value=superficie(),step=.1)
    if st.button("Guardar superficie"):
        supabase.table("farm_config").upsert({"id":1,"hectares":area,"updated_by":ss["user_id"]}).execute()
        invalidar("farm_config")
        st.rerun()
    st.subheader("Conciliación inicial")
    st.warning("Las aportaciones antiguas son de consulta. Si representan efectivo real pendiente de justificar, resuélvelo antes de confirmar. Las ventas antiguas requieren registrar cobros. Verifica los pagos con fecha estimada.")
    lista(consultar("contributions"),"archivo")
    historial4([r for r in activos if r["legado"]],"importacion")
    if not buscar("Conciliar"):
        ok=st.checkbox("He comprobado aportaciones, pagos, cobros, saldos y devoluciones históricas.")
        if st.button("Confirmar conciliación",disabled=not ok):guardar("Conciliar",HOY,"Revisión inicial realizada")
    else:st.success("Conciliación inicial confirmada.")
    st.subheader("Cierre hasta una fecha")
    st.warning("El cierre impide registrar o rectificar operaciones con fecha igual o anterior. Revisa antes los extractos y descarga una copia.")
    f=st.date_input("Último día cerrado",HOY-timedelta(days=1),max_value=HOY-timedelta(days=1))
    if st.checkbox("Confirmo el cierre definitivo",key=f"cierre{f}") and st.button("Cerrar periodo"):guardar("Cierre",f,"Cierre de periodo")
elif page=="Inventario":
    inventory=consultar("inventory")
    st.caption("Control físico manual. Registra la compra en Gastos y el consumo económico en Asignación de costes.")
    st.subheader("Inventario de insumos")
    with st.form("inventory_add",clear_on_submit=True):
        prod=st.text_input("Producto"); cat=st.selectbox("Tipo",["Semillas y plántulas","Fertilizantes","Agroquímicos","Herramientas","Combustible","Otros"])
        qty=cantidad("Cantidad"); unit=st.text_input("Unidad"); minimum=cantidad("Stock mínimo"); loc=st.text_input("Ubicación")
        ok=st.form_submit_button("Guardar producto")
    if ok and errores_cantidad:
        st.error("Revisa " + ", ".join(errores_cantidad) + ". Escribe un número sin separador de miles, por ejemplo 2 o 0,5.")
        st.stop()
    if ok:
        if prod.strip(): insert("inventory",{"product":prod,"category":cat,"quantity":qty,"unit":unit,"min_stock":minimum,"location":loc}); st.session_state["aviso"]="Producto guardado."; st.rerun()
        else: st.warning("Escribe el nombre.")
    if inventory:
        mostrar(historial(inventory,"inventory"))
        opciones={f"{x['product']} · {x.get('location') or ''} · {x['id']}":x for x in inventory}
        item=opciones[st.selectbox("Ajustar existencias",list(opciones))]
        with st.form(f"ajuste_{item['id']}"):
            ajuste=st.radio("Movimiento",["Salida","Entrada"],horizontal=True)
            unidades=cantidad("Unidades a mover")
            if st.form_submit_button("Actualizar inventario"):
                anterior=float(item["quantity"] or 0)
                nuevo=round(anterior+(unidades if ajuste=="Entrada" else -unidades),6)
                if nuevo<0 or unidades<=0 or errores_cantidad:
                    st.error("Revisa la cantidad o las existencias disponibles.")
                else:
                    comprobar_doble("stock",(item["id"],ajuste,unidades))
                    cambios=supabase.table("inventory").update({"quantity":nuevo,"updated_by":ss["user_id"]}).eq("id",item["id"]).eq("quantity",anterior).execute()
                    invalidar("inventory")
                    if cambios.data:
                        ss["ultima_alta"]=("stock",(item["id"],ajuste,unidades),time.monotonic())
                        ss["aviso"]="Inventario actualizado."
                        st.rerun()
                    else:st.warning("No se pudo confirmar el cambio. Actualiza el inventario.")
    else:
        st.info("Inventario vacío.")
    low=[i for i in inventory if float(i.get("quantity") or 0)<=float(i.get("min_stock") or 0)]
    if low: st.warning("Stock bajo: "+", ".join(i["product"] for i in low))
elif page=="Facturas y recibos":
    receipts=consultar("receipts")
    st.subheader("Facturas, recibos y comprobantes")
    st.caption("El comprobante solo sirve de respaldo. Registra el pago una sola vez en Gastos o Jornales e indica el socio que pagó.")
    st.caption("Archivos privados en Supabase Storage. Los socios autenticados pueden abrirlos desde la aplicación.")
    with st.form("receipt_add",clear_on_submit=True):
        dt=st.date_input("Fecha documento",HOY); typ=st.selectbox("Tipo",["Factura","Recibo","Comprobante de transferencia","Otro"])
        number=st.text_input("Número / referencia"); amount=st.number_input("Importe COP",min_value=0,step=1,format="%d")
        issuer=st.text_input("Emisor / establecimiento"); related=st.selectbox("Relacionado con",["Gasto","Liquidación","Venta","Otro"])
        notes=st.text_area("Notas"); file=st.file_uploader("Adjuntar fotografía o PDF",type=["pdf","png","jpg","jpeg","webp"])
        ok=st.form_submit_button("Guardar documento")
    if ok and errores_cantidad:
        st.error("Revisa " + ", ".join(errores_cantidad) + ". Escribe un número sin separador de miles, por ejemplo 2 o 0,5.")
        st.stop()
    if ok:
        firma=(str(dt),typ,number,amount,issuer,related,notes,(file.name,file.size) if file else None)
        comprobar_doble("receipts",firma)
        path=None
        if file:
            path=f'{st.session_state["user_id"]}/{datetime.now().strftime("%Y%m%d%H%M%S%f")}_{file.name.replace(" ","_")}'
            try: supabase.storage.from_(BUCKET).upload(path,file.getvalue(),{"content-type":file.type,"upsert":"false"})
            except Exception as e: st.error("No se pudo subir el archivo. Comprueba el bucket privado y sus políticas."); st.stop()
        insert("receipts",{"doc_date":str(dt),"doc_type":typ,"number":number,"amount":amount,"related":related,"issuer":issuer,"notes":notes,"storage_path":path,"file_name":file.name if file else None},firma)
        st.session_state["aviso"]="Documento guardado."; st.rerun()
    if receipts:
        visibles=historial(receipts,"receipts")
        mostrar(visibles)
        with_file=[r for r in visibles if r.get("storage_path")]
        if with_file:
            file_opts={f'{r.get("doc_type")} · {r.get("file_name") or r.get("number") or r["id"]} · {str(r.get("id"))[:8]}':r for r in with_file}
            chosen_file=st.selectbox("Abrir un archivo adjunto",list(file_opts))
            if st.button("Generar enlace"):
                try:
                    signed=supabase.storage.from_(BUCKET).create_signed_url(file_opts[chosen_file]["storage_path"],300)
                    st.link_button("Abrir archivo (enlace válido 5 minutos)",signed["signedURL"])
                except Exception: st.warning("No se pudo generar el enlace. Comprueba permisos de Storage.")
    else: st.info("No hay documentos.")
