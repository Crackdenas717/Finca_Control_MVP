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
st.set_page_config(page_title="Finca Control 3.0", page_icon="🍌", layout="wide")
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
    st.markdown('<div class="hero"><h1>🍌 FINCA CONTROL 3.0</h1><p>Administración agrícola y financiera compartida · COP</p></div>',unsafe_allow_html=True)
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
    if tabla=="workers":
        st.session_state["columna_pago"]=bool(filas and "paid_by" in filas[0])
        filas=[leer_jornal(r) for r in filas]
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

def update(table,rid,data):
    supabase.table(table).update(dict(data,updated_by=st.session_state["user_id"])).eq("id",rid).execute()
    invalidar(table)

def delete(table,rid):
    supabase.table(table).delete().eq("id",rid).execute()
    invalidar(table)

def admin():
    return st.session_state.get("role")=="admin"
if "role" not in st.session_state:
    try:
        roles=supabase.table("user_roles").select("role").eq("user_id",st.session_state["user_id"]).execute().data
        st.session_state["role"]=roles[0]["role"] if roles else "partner"
    except Exception:
        st.error("Falta aplicar la migración SQL de Finca Control 2.0. No continúes registrando cambios hasta ejecutarla.")
        st.stop()
SOCIOS={"STIVEN LOZADA":33.34,"JAVIER CORREA":33.33,"BRAYAN CARDENAS":33.33}
META_POR_SOCIO = 46_665_500  # Pesos colombianos por socio
PAGADORES=[*SOCIOS,"Caja común"]

from postgrest.exceptions import APIError

MARCA = " [FC-pago-v1:"

def leer_jornal(fila):
    registro = dict(fila)
    labor, marca, final = (fila.get("task") or "").rpartition(MARCA)
    if marca and final.endswith("]") and final[:-1] in SOCIOS and fila.get("status") == "Pagado":
        registro["task"] = labor
        registro["paid_by"] = fila.get("paid_by") or final[:-1]
    registro.setdefault("paid_by", None)
    return registro

def preparar_jornal(cambios, anterior, columna):
    valores = dict(cambios)
    if "task" not in valores and "paid_by" not in valores:
        return valores
    labor = valores.get("task", anterior.get("task") or "")
    socio = valores.pop("paid_by", anterior.get("paid_by"))
    if MARCA in (labor or ""):
        raise ValueError("La labor contiene una etiqueta reservada. Cambia la descripción.")
    if columna:
        valores["paid_by"] = socio
        valores["task"] = labor
    elif socio:
        valores["task"] = f"{labor or ''}{MARCA}{socio}]"
    return valores

def guardar_jornal(cambios, anterior=None):
    try:
        valores = preparar_jornal(cambios, anterior or {}, st.session_state.get("columna_pago",False))
        if anterior is None:
            insert("workers", valores)
        else:
            update("workers", anterior["id"], valores)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()
    except APIError as exc:
        codigo = str(getattr(exc, "code", "") or "desconocido")
        pista = {"42501":"Revisa los permisos de escritura del usuario.",
                 "22001":"Prueba con una descripción de labor más corta.",
                 "23502":"Falta un campo obligatorio.",
                 "23514":"Un valor incumple una regla de la tabla.",
                 "PGRST204":"Revisa las columnas de la tabla workers."}.get(codigo,
                 "Consulta el registro de errores de Supabase para identificar la causa.")
        st.error(f"Supabase rechazó el jornal (código {codigo}). {pista}")
        st.stop()

def normalizar(nombre):
    return " ".join((nombre or "").upper().split())

def metas_aportes(aportes):
    acumulado = dict.fromkeys(SOCIOS, 0)
    sin_asignar = 0
    for fila in aportes:
        nombre = normalizar(fila.get("partner"))
        if nombre in acumulado:
            acumulado[nombre] += float(fila.get("amount") or 0)
        else:
            sin_asignar += 1
    return [(nombre, valor, max(0, META_POR_SOCIO - valor),
             max(0, valor - META_POR_SOCIO)) for nombre, valor in acumulado.items()], sin_asignar

def mostrar_metas(aportes):
    filas, sin_asignar = metas_aportes(aportes)
    st.markdown("#### Meta de aportaciones")
    st.write(f"**{money(META_POR_SOCIO)} COP por socio** · Meta total {money(META_POR_SOCIO * len(SOCIOS))} COP")
    st.caption("Solo se suman las aportaciones registradas desde el inicio. Los gastos y jornales pagados directamente se reconocen en el balance de costes.")
    for nombre, aportado, pendiente, excedente in filas:
        estado = f"Faltan {money(pendiente)}" if pendiente else "Meta cumplida"
        if excedente:
            estado = f"Excedente de {money(excedente)}"
        st.write(f"**{nombre}** · Aportado {money(aportado)} · {estado}")
        st.progress(max(0.0, min(1.0, aportado / META_POR_SOCIO)))
    st.caption("Pendiente entre los tres socios, sin compensar excedentes: " + money(sum(f[2] for f in filas)) + " COP")
    if sin_asignar:
        st.warning(f"Hay {sin_asignar} aportaciones sin socio reconocido. Revisa los nombres en Gestión de registros.")
    st.divider()

def balance(gastos, aportes, jornales):
    coste=sum(float(r.get("total") or 0) for r in gastos+jornales)
    filas=[]
    for nombre,pct in SOCIOS.items():
        efectivo=sum(float(r.get("amount") or 0) for r in aportes if normalizar(r.get("partner"))==nombre)
        compras=sum(float(r.get("total") or 0) for r in gastos if normalizar(r.get("paid_by"))==nombre)
        pagos=sum(float(r.get("total") or 0) for r in jornales if r.get("status")=="Pagado" and normalizar(r.get("paid_by"))==nombre)
        credito=efectivo+compras+pagos
        cuota=round(coste*pct/100,2)
        filas.append({"Socio":nombre,"Participación %":pct,"Aportaciones COP":efectivo,
                      "Gastos pagados COP":compras,"Jornales pagados COP":pagos,
                      "Total acreditado COP":credito,"Parte del coste COP":cuota,
                      "Saldo a favor / (pendiente) COP":round(credito-cuota,2)})
    return filas

def navegar(destino):
    st.session_state["seccion"]=destino
    st.session_state["cerrar_menu"]=True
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
            hoja=writer.sheets[name[:31]]
            for indice,col in enumerate(df,1):
                if es_peso(col):
                    for fila in range(2,len(df)+2):
                        hoja.cell(fila,indice).number_format="#,##0"
    return out.getvalue()
def period_filter(rows,field,start,end):
    return [r for r in rows if r.get(field) and start<=str(r[field])[:10]<=end]

SECCIONES={
    "Dashboard":("expenses","workers","sales","contributions"),
    "Gastos y compras":("expenses",),
    "Aportaciones":("contributions",),
    "Trabajadores y jornales":("workers",),
    "Inventario":("inventory",),
    "Facturas y recibos":("receipts",),
    "Ingresos y ventas":("sales",),
    "Producción y cosecha":("harvests",),
    "Gestión de registros":(),
    "Socios y balances":("expenses","contributions","workers"),
    "Informes":("expenses","contributions","workers","sales","harvests","farm_config"),
    "Auditoría":("audit_log",),
    "Administración":("farm_config",)
}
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

with st.sidebar:
    st.markdown("## 🍌 FINCA CONTROL")
    st.caption("Plantación de plátano · 3–5 ha")
    menu=[ "Dashboard","Gastos y compras","Aportaciones","Trabajadores y jornales","Inventario",
          "Facturas y recibos","Ingresos y ventas","Producción y cosecha","Gestión de registros",
          "Socios y balances","Informes","Auditoría"]
    if admin(): menu.append("Administración")
    page=st.session_state.get("seccion","Dashboard")
    if page not in menu:
        page="Dashboard"
    for destino in menu:
        st.button(destino,key="nav_"+destino,on_click=navegar,args=(destino,),
                  type="primary" if destino==page else "secondary",use_container_width=True)
    st.divider(); st.caption(st.session_state["user_email"])
    st.caption("Los resúmenes se actualizan cada 5 minutos.")
    if st.button("🔄 Actualizar ahora",use_container_width=True):
        st.session_state.pop("filas",None)
    if st.button("Cerrar sesión",use_container_width=True): logout()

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
if st.session_state.pop("jornal_guardado",False):
    st.success("Jornal actualizado correctamente.")

st.markdown('<div class="hero"><h1>🍌 FINCA CONTROL 3.0</h1><p>Control de inversión, gastos, producción y rentabilidad · Pesos colombianos</p></div>',unsafe_allow_html=True)
if page in ("Dashboard","Socios y balances","Auditoría"):
    st_autorefresh(interval=REFRESH_SECONDS*1000,key="refresh_"+page)
if st.session_state.get("aviso"):
    st.success(st.session_state.pop("aviso"))
data={t:consultar(t) for t in SECCIONES[page]}
if data:
    instante=min(st.session_state["filas"][t][1] for t in data)
    hora=datetime.fromtimestamp(instante,timezone(timedelta(hours=-5)))
    st.caption(f"Datos consultados desde las {hora:%H:%M:%S} · Hora de Colombia")
expenses,workers,sales,contributions,inventory,harvests,receipts,farm_config=(
    data.get(t,[]) for t in ("expenses","workers","sales","contributions","inventory","harvests","receipts","farm_config"))
cost_exp=sum(float(x.get("total") or 0) for x in expenses)
cost_workers=sum(float(x.get("total") or 0) for x in workers)
sales_total=sum(float(x.get("total") or 0) for x in sales)
contrib_total=sum(float(x.get("amount") or 0) for x in contributions)
if page=="Dashboard":
    st.subheader("Resumen de la finca")
    a,b,c,d=st.columns(4)
    a.metric("Gastos registrados",money(cost_exp))
    b.metric("Aportaciones",money(contrib_total))
    c.metric("Ventas",money(sales_total))
    d.metric("Ventas − gastos y jornales",money(sales_total-cost_exp-cost_workers))
    st.metric("Jornales pendientes de pago", money(sum(float(r.get("total") or 0) for r in workers if r.get("status")=="Pendiente")))
    l,r=st.columns(2)
    with l:
        st.markdown("#### Gastos por categoría")
        if expenses: st.bar_chart(pd.DataFrame(expenses).groupby("category")["total"].sum())
        else: st.info("Aún no hay gastos.")
    with r:
        st.markdown("#### Últimos movimientos")
        recent=sorted(expenses+contributions+sales,key=lambda x:x.get("created_at") or "",reverse=True)[:10]
        if recent:
            tabla(frame(recent),use_container_width=True,hide_index=True)
        else:
            st.info("Sin movimientos.")
    st.caption("Nota: el resultado incluye los jornales registrados aparte. No dupliques esos mismos jornales también como gastos.")
elif page=="Gastos y compras":
    st.subheader("Registrar gasto o compra")
    with st.form("expense_add",clear_on_submit=True):
        x1,x2=st.columns(2)
        with x1:
            f=st.date_input("Fecha",date.today()); cat=st.selectbox("Categoría",["Preparación del terreno","Semillas y plántulas","Fertilizantes","Agroquímicos","Mano de obra","Transporte","Maquinaria y herramientas","Riego","Otros"])
            desc=st.text_input("Descripción"); supplier=st.text_input("Proveedor")
        with x2:
            qty=cantidad("Cantidad"); unit=st.text_input("Unidad")
            price=st.number_input("Precio unitario COP",min_value=0,step=1000,format="%d")
            payer=st.selectbox("Pagado por",["",*PAGADORES])
        notes=st.text_area("Observaciones"); st.write("**Total:**",money(qty*price))
        ok=st.form_submit_button("Guardar gasto",use_container_width=True)
    if ok and errores_cantidad:
        st.error("Revisa " + ", ".join(errores_cantidad) + ". Escribe un número sin separador de miles, por ejemplo 2 o 0,5.")
        st.stop()
    if ok:
        if not payer or not desc.strip() or qty*price<=0: st.warning("Completa pagador, descripción e importe.")
        else:
            insert("expenses",{"spent_on":str(f),"category":cat,"description":desc,"supplier":supplier,"quantity":qty,"unit":unit,"unit_price":price,"total":qty*price,"paid_by":payer,"notes":notes})
            st.session_state["aviso"]="Gasto guardado."; st.rerun()
    st.divider(); st.markdown("#### Historial y edición")
    exportar("finca_gastos.xlsx",lambda: {"Gastos":expenses})
    if expenses:
        visibles=historial(expenses,"expenses")
        if not visibles: st.stop()
        mostrar(visibles)
        choices={f'{r["spent_on"]} · {r["description"]} · {money(r["total"])} · {r["id"]}':r for r in visibles}
        label=st.selectbox("Selecciona un gasto para modificar",list(choices))
        rec=choices[label]
        with st.form(f"expense_edit_{rec['id']}"):
            desc2=st.text_input("Descripción",rec.get("description","")); total2=st.number_input("Total COP",min_value=0.0,value=float(rec.get("total") or 0),step=1000.0,format="%.0f")
            opciones=list(dict.fromkeys([rec.get("paid_by") or "",*PAGADORES]))
            payer2=st.selectbox("Pagado por",opciones,key=f"pagador_{rec['id']}")
            note2=st.text_area("Observaciones",rec.get("notes") or "")
            save=st.form_submit_button("Guardar cambios")
        if save:
            update("expenses",rec["id"],{"description":desc2,"total":total2,"paid_by":payer2,"notes":note2})
            st.session_state["aviso"]="Modificación guardada y auditada."; st.rerun()
        if admin():
            with st.expander("Eliminar gasto (solo administrador)"):
                confirm=st.checkbox("Confirmo que deseo eliminar este gasto",key=f"eliminar_{rec['id']}")
                if st.button("Eliminar gasto seleccionado",disabled=not confirm):
                    delete("expenses",rec["id"]); st.session_state["aviso"]="Eliminado. La auditoría conserva el evento."; st.rerun()
    else: st.info("No hay gastos registrados.")
elif page=="Aportaciones":
    st.subheader("Aportaciones de socios")
    with st.form("contrib_add",clear_on_submit=True):
        p=st.selectbox("Socio",["",*SOCIOS]); amt=st.number_input("Importe COP",min_value=0,step=10000,format="%d")
        dt=st.date_input("Fecha",date.today()); method=st.selectbox("Forma",["Efectivo","Transferencia","Consignación","Otro"])
        ref=st.text_input("Referencia"); note=st.text_area("Observaciones")
        ok=st.form_submit_button("Registrar aportación")
    if ok and errores_cantidad:
        st.error("Revisa " + ", ".join(errores_cantidad) + ". Escribe un número sin separador de miles, por ejemplo 2 o 0,5.")
        st.stop()
    if ok:
        if not p.strip() or amt<=0: st.warning("Indica socio e importe.")
        else: insert("contributions",{"partner":p,"amount":amt,"contributed_on":str(dt),"method":method,"reference":ref,"notes":note}); st.session_state["aviso"]="Aportación registrada."; st.rerun()
    mostrar_metas(contributions)
    if contributions:
        mostrar(historial(contributions,"contributions"))
    else:
        st.info("Sin aportaciones.")
elif page=="Trabajadores y jornales":
    st.subheader("Trabajadores y jornales")
    with st.form("worker_add",clear_on_submit=True):
        worker=st.text_input("Trabajador"); dt=st.date_input("Fecha",date.today()); task=st.text_input("Labor")
        days=cantidad("Jornales"); rate=st.number_input("Valor por jornal COP",min_value=0,step=1000,format="%d")
        pagador=st.selectbox("¿Quién pagó el jornal?",["Pendiente de pago",*SOCIOS])
        ok=st.form_submit_button("Guardar jornal")
    if ok and errores_cantidad:
        st.error("Revisa " + ", ".join(errores_cantidad) + ". Escribe un número sin separador de miles, por ejemplo 2 o 0,5.")
        st.stop()
    if ok:
        if not worker.strip() or days*rate<=0:
            st.warning("Completa trabajador y valor.")
        else:
            pagado=pagador in SOCIOS
            guardar_jornal({"worker":worker.strip(),"work_date":str(dt),"task":task,"days":days,
                              "daily_rate":rate,"total":days*rate,"status":"Pagado" if pagado else "Pendiente",
                              "paid_by":pagador if pagado else None})
            st.session_state["jornal_guardado"]=True
            st.rerun()
    if workers:
        pendientes=[r for r in workers if r.get("status")=="Pendiente"]
        faltan=[r for r in workers if r.get("status")=="Pagado" and not r.get("paid_by")]
        st.metric("Pendiente de pago",money(sum(float(r.get("total") or 0) for r in pendientes)))
        if faltan:
            st.warning(f"{len(faltan)} jornales ya pagados sin socio identificado. Asigna el pagador sin volver a registrar el coste.")
        st.markdown("#### Registrar o corregir un pago")
        estado=st.selectbox("Mostrar",["Todos","Pendientes","Pagados sin socio","Pagados"])
        grupo={"Todos":workers,"Pendientes":pendientes,"Pagados sin socio":faltan,
               "Pagados":[r for r in workers if r.get("status")=="Pagado"]}[estado]
        visibles=historial(grupo,"workers")
        if not visibles: st.stop()
        registros={r["id"]:r for r in visibles}
        def etiqueta(i):
            r=registros[i]
            return f"{r['work_date']} · {r['worker']} · {r.get('task') or ''} · {money(r['total'])} · {r['status']} · {r.get('paid_by') or 'Sin asignar'} · {str(i)[:8]}"
        rid=st.selectbox("Jornal",list(registros),format_func=etiqueta)
        with st.form(f"pago_{rid}"):
            socio=st.selectbox("Socio que pagó",["",*SOCIOS],key=f"socio_{rid}")
            guardar=st.form_submit_button("Confirmar pago o corregir socio")
        if guardar:
            if not socio:
                st.warning("Selecciona el socio que pagó.")
            else:
                guardar_jornal({"status":"Pagado","paid_by":socio}, registros[rid])
                st.session_state["jornal_guardado"]=True
                st.rerun()
        mostrar(visibles)
    else:
        st.info("Sin jornales.")
elif page=="Inventario":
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
    else:
        st.info("Inventario vacío.")
    low=[i for i in inventory if float(i.get("quantity") or 0)<=float(i.get("min_stock") or 0)]
    if low: st.warning("Stock bajo: "+", ".join(i["product"] for i in low))
elif page=="Facturas y recibos":
    st.subheader("Facturas, recibos y comprobantes")
    st.caption("Archivos privados en Supabase Storage. Los socios autenticados pueden abrirlos desde la aplicación.")
    with st.form("receipt_add",clear_on_submit=True):
        dt=st.date_input("Fecha documento",date.today()); typ=st.selectbox("Tipo",["Factura","Recibo","Comprobante de transferencia","Otro"])
        number=st.text_input("Número / referencia"); amount=st.number_input("Importe COP",min_value=0,step=1,format="%d")
        issuer=st.text_input("Emisor / establecimiento"); related=st.selectbox("Relacionado con",["Gasto","Aportación","Venta","Otro"])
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
elif page=="Ingresos y ventas":
    st.subheader("Ingresos y ventas")
    with st.form("sales_add",clear_on_submit=True):
        dt=st.date_input("Fecha",date.today()); buyer=st.text_input("Comprador"); prod=st.text_input("Producto",value="Plátano")
        qty=cantidad("Cantidad"); unit=st.selectbox("Unidad",["kg","toneladas","racimos","cajas"])
        price=st.number_input("Precio unitario COP",min_value=0,step=1,format="%d"); notes=st.text_area("Observaciones")
        ok=st.form_submit_button("Guardar venta")
    if ok and errores_cantidad:
        st.error("Revisa " + ", ".join(errores_cantidad) + ". Escribe un número sin separador de miles, por ejemplo 2 o 0,5.")
        st.stop()
    if ok:
        if qty*price<=0: st.warning("Cantidad y precio deben ser mayores que cero.")
        else: insert("sales",{"sale_date":str(dt),"buyer":buyer,"product":prod,"quantity":qty,"unit":unit,"unit_price":price,"total":qty*price,"notes":notes}); st.session_state["aviso"]="Venta guardada."; st.rerun()
    if sales:
        mostrar(historial(sales,"sales"))
    else:
        st.info("Sin ventas.")
elif page=="Producción y cosecha":
    st.subheader("Producción y cosecha")
    with st.form("harvest_add",clear_on_submit=True):
        dt=st.date_input("Fecha",date.today()); plot=st.text_input("Lote / parcela"); quality=st.selectbox("Calidad",["Primera","Segunda","Tercera","Mixta"])
        qty=cantidad("Cantidad cosechada"); unit=st.selectbox("Unidad",["kg","toneladas","racimos","cajas"])
        rejected=cantidad("Cantidad descartada"); notes=st.text_area("Observaciones")
        ok=st.form_submit_button("Registrar cosecha")
    if ok and errores_cantidad:
        st.error("Revisa " + ", ".join(errores_cantidad) + ". Escribe un número sin separador de miles, por ejemplo 2 o 0,5.")
        st.stop()
    if ok:
        if qty<=0: st.warning("Introduce cantidad.")
        else: insert("harvests",{"harvest_date":str(dt),"plot":plot,"quality":quality,"quantity":qty,"unit":unit,"rejected":rejected,"notes":notes}); st.session_state["aviso"]="Cosecha guardada."; st.rerun()
    if harvests:
        mostrar(historial(harvests,"harvests"))
    else:
        st.info("Sin cosechas.")
elif page=="Gestión de registros":
    st.subheader("Edición y control de movimientos")
    st.caption("Los cambios quedan registrados automáticamente en Auditoría. La eliminación está reservada al administrador.")
    labels={"expenses":"Gastos","contributions":"Aportaciones","workers":"Jornales","inventory":"Inventario","receipts":"Facturas/recibos","sales":"Ventas","harvests":"Cosechas"}
    table_label=st.selectbox("Tipo de registro",list(labels.values()))
    table=next(k for k,v in labels.items() if v==table_label)
    records=consultar(table)
    if records:
        records=historial(records,table)
        if not records: st.stop()
        df=frame(records)
        protected=[c for c in ["id","created_at","created_by"] if c in df.columns]
        if table=="workers":
            protected.extend(["status","paid_by"])
            st.caption("Para registrar o corregir pagos, abre Trabajadores y jornales.")
        edited=st.data_editor(df,column_config=formato_editor(df),use_container_width=True,hide_index=True,num_rows="fixed",disabled=protected,key=f"edit_{table}_{tuple(r['id'] for r in records)}")
        if st.button("Guardar cambios de esta tabla",key=f"save_{table}"):
            original={str(r["id"]):r for r in records}
            changed=0
            for row in edited.to_dict("records"):
                rid=str(row["id"]); old=original.get(rid,{})
                payload={k:(None if pd.isna(v) else v) for k,v in row.items() if k not in protected and k not in ["id","created_at","created_by","updated_by"] and str(v)!=str(old.get(k))}
                if payload:
                    if table=="workers":
                        guardar_jornal(payload,old)
                    else:
                        update(table,rid,payload)
                    changed+=1
            if changed: st.session_state["aviso"]=f"{changed} registro(s) actualizado(s) y auditado(s)."; st.rerun()
            else: st.info("No detecté cambios.")
        if admin():
            with st.expander("Eliminar un registro"):
                opts={f'{r.get("id")} · {r.get("description") or r.get("partner") or r.get("worker") or r.get("product") or r.get("number") or r.get("buyer") or "Registro"}':r for r in records}
                chosen=st.selectbox("Registro",list(opts),key=f"del_{table}")
                sure=st.checkbox("Confirmo la eliminación; quedará registrada en auditoría",key=f"confirm_{table}_{opts[chosen]['id']}")
                if st.button("Eliminar definitivamente",disabled=not sure,key=f"delete_{table}"):
                    delete(table,opts[chosen]["id"]); st.session_state["aviso"]="Registro eliminado y evento auditado."; st.rerun()
    else: st.info("No hay registros en esta tabla.")
elif page=="Socios y balances":
    mostrar_metas(contributions)
    st.subheader("Balance individual de los socios")
    st.info("Se reparten todos los costes, incluidos los jornales pendientes. Cada pago se acredita al socio que lo hizo. Los gastos de caja común no se acreditan de nuevo.")
    total_project=cost_exp+cost_workers
    rows_out=balance(expenses,contributions,workers)
    revisar=[r for r in contributions if normalizar(r.get("partner")) not in SOCIOS]
    revisar.extend(r for r in expenses if normalizar(r.get("paid_by")) not in [*SOCIOS,"CAJA COMÚN"])
    revisar.extend(r for r in workers if r.get("status")=="Pagado" and normalizar(r.get("paid_by")) not in SOCIOS)
    if revisar:
        st.warning(f"{len(revisar)} movimientos sin socio reconocido. Revisa estos registros antes de liquidar saldos.")
        tabla(frame(revisar),hide_index=True)
    tabla(pd.DataFrame(rows_out),use_container_width=True,hide_index=True)
    st.caption("Saldo positivo = ha cubierto más que su parte estimada. Saldo negativo = tiene una aportación pendiente estimada. No equivale por sí solo a una deuda legal entre socios.")
    st.metric("Coste total considerado",money(total_project))
elif page=="Informes":
    st.subheader("Informes mensuales y anuales")
    today=date.today(); year=st.selectbox("Año",list(range(today.year-5,today.year+2)),index=5)
    month=st.selectbox("Mes",["Todo el año","Enero","Febrero","Marzo","Abril","Mayo","Junio","Julio","Agosto","Septiembre","Octubre","Noviembre","Diciembre"])
    month_num=["Todo el año","Enero","Febrero","Marzo","Abril","Mayo","Junio","Julio","Agosto","Septiembre","Octubre","Noviembre","Diciembre"].index(month)
    start=f"{year}-01-01" if month_num==0 else f"{year}-{month_num:02d}-01"
    end=f"{year}-12-31" if month_num==0 else f"{year}-{month_num:02d}-31"
    ex=period_filter(expenses,"spent_on",start,end); co=period_filter(contributions,"contributed_on",start,end)
    sa=period_filter(sales,"sale_date",start,end); ha=period_filter(harvests,"harvest_date",start,end)
    wo=period_filter(workers,"work_date",start,end)
    exsum=sum(float(x.get("total") or 0) for x in ex); sasum=sum(float(x.get("total") or 0) for x in sa)
    x,y,z=st.columns(3); x.metric("Gastos del periodo",money(exsum)); y.metric("Ventas del periodo",money(sasum)); z.metric("Resultado",money(sasum-exsum))
    st.markdown("#### Evolución mensual de gastos e ingresos")
    monthly=[]
    for m in range(1,13):
        key=f"{year}-{m:02d}"
        monthly.append({"Mes":key,"Gastos":sum(float(x.get("total") or 0) for x in expenses if str(x.get("spent_on","")).startswith(key)),
                        "Ventas":sum(float(x.get("total") or 0) for x in sales if str(x.get("sale_date","")).startswith(key))})
    st.line_chart(pd.DataFrame(monthly).set_index("Mes"))
    exportar(f"informe_finca_{year}_{month_num:02d}.xlsx",lambda: {"Gastos":ex,"Aportaciones":co,"Jornales":wo,"Ventas":sa,"Cosechas":ha})
    # Unit conversion: do not infer bunches/boxes into kilograms.
    kg=sum(float(h["quantity"])*(1000 if h.get("unit")=="toneladas" else 1) for h in ha if h.get("unit") in ["kg","toneladas"])
    period_cost=exsum+sum(float(w.get("total") or 0) for w in wo)
    hectares=float(farm_config[0]["hectares"]) if farm_config else 4.0
    st.metric("Coste registrado por hectárea",money(period_cost/hectares))
    st.caption(f"Superficie configurada: {hectares:g} ha. El cálculo incluye gastos y jornales registrados en el periodo.")
    if kg>0:
        st.metric("Coste registrado por kg cosechado",money(period_cost/kg))
    else:
        st.info("Para calcular coste/kg, registra cosechas en kg o toneladas. Racimos y cajas no se convierten sin un peso real.")
elif page=="Auditoría":
    st.subheader("Registro de auditoría")
    st.caption("Historial automático de altas, modificaciones y eliminaciones. El registro lo genera la base de datos.")
    logs=data["audit_log"]
    if logs:
        tabla(frame(historial(logs,"audit_log")),use_container_width=True,hide_index=True)
    else:
        st.info("Todavía no hay eventos auditados.")
    exportar("auditoria_finca.xlsx",lambda: {"Auditoría":logs})
elif page=="Administración" and admin():
    st.subheader("Configuración de socios y participaciones")
    current_hectares=float(farm_config[0]["hectares"]) if farm_config else 4.0
    with st.form("farm_area"):
        hectares=st.number_input("Superficie real de la finca (hectáreas)",min_value=0.1,max_value=1000.0,value=current_hectares,step=0.1)
        save_area=st.form_submit_button("Guardar superficie")
    if save_area:
        supabase.table("farm_config").upsert({"id":1,"hectares":hectares,"updated_by":st.session_state["user_id"]}).execute(); invalidar("farm_config")
        st.session_state["aviso"]="Superficie guardada."; st.rerun()
    st.markdown("#### Participaciones fijas")
    for nombre,pct in SOCIOS.items():
        st.write(f"{nombre} · {pct:.2f} %".replace(".",","))
    st.divider()
    st.markdown("#### Exportación general")
    exportar("respaldo_finca_control.xlsx",lambda: {t:consultar(t) for t in ["expenses","contributions","workers","inventory","sales","harvests","receipts","audit_log"]})
    st.markdown("#### Permisos")
    st.write("Los socios pueden consultar, registrar y modificar datos. Solo el administrador puede eliminar registros.")
    st.caption("Para asignar administradores, sigue las instrucciones de migration_v2.sql.")
st.divider()
st.caption("Finca Control 3.0 · Supabase PostgreSQL + Storage · COP · Actualización manual desde el menú")
