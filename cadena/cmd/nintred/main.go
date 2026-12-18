// nintred corre la red de prueba de los nodos pasivos (un validador) y liquida sus épocas.
//
//	nintred run    --home DIR --config red.json [--rpc-port 27757]
//	nintred settle --home DIR --packet paquete.json [--rpc-port 27757]
//	nintred status --home DIR [--rpc-port 27757]
//	nintred generador --home DIR --epoca N [--rpc-port P]   (versión del generador activa y última humana)
//	nintred software --home DIR --epoca N [--rpc-port P]    (motor de inferencia activo y versiones de la app)
//	nintred identidad --home DIR     (red con varios validadores: claves públicas que este equipo aporta)
//	nintred api --rpc-port P --api-port A   (API REST para monederos y /rpc filtrado, junto a un nodo en marcha; no toca la cadena)
//
// Red con varios validadores: red.json lleva además "genesis_time" (RFC 3339, igual para todos),
// "validators": [{"name","pub_key" (ed25519 en base64),"power"}], "accounts": {"relayer": "nint1…",
// "<etiqueta de nodo>": "nint1…"} (las cuentas las elige cada operador: así todos los validadores
// arrancan con el mismo estado), "peers": ["id@host:puerto", …] y "p2p_listen" ("tcp://0.0.0.0:26656").
//
// red.json: {"chain_id": "...", "network": "...", "committee": ["hex", ...], "threshold": 2,
// "nodes": {"<clave pública del nodo>": "<etiqueta>", ...}, "policy": {campos opcionales de GenesisPolicy}}
// Cada nodo recibe una cuenta de prueba (clave en DIR/config/cuenta-<etiqueta>.key); la cuenta
// "relayer" envía las liquidaciones. Unidades de prueba sin valor económico.
package main

import (
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"slices"
	"sort"
	"strings"
	"syscall"
	"time"

	cfg "github.com/cometbft/cometbft/config"
	cmted25519 "github.com/cometbft/cometbft/crypto/ed25519"
	cmtlog "github.com/cometbft/cometbft/libs/log"
	"github.com/cometbft/cometbft/node"
	"github.com/cometbft/cometbft/p2p"
	"github.com/cometbft/cometbft/privval"
	"github.com/cometbft/cometbft/proxy"
	rpc "github.com/cometbft/cometbft/rpc/client/http"
	cmttypes "github.com/cometbft/cometbft/types"
	dbm "github.com/cosmos/cosmos-db"
	"github.com/cosmos/cosmos-sdk/crypto/keys/secp256k1"
	"github.com/cosmos/cosmos-sdk/server"
	sdk "github.com/cosmos/cosmos-sdk/types"
	authtypes "github.com/cosmos/cosmos-sdk/x/auth/types"
	banktypes "github.com/cosmos/cosmos-sdk/x/bank/types"
	"google.golang.org/protobuf/encoding/protowire"
	nint "nint.local/cosmos-proof"
)

type redConfig struct {
	ChainID   string             `json:"chain_id"`
	Network   string             `json:"network"`
	Committee []string           `json:"committee"`
	Threshold int                `json:"threshold"`
	Nodes     map[string]string  `json:"nodes"`
	Policy    nint.GenesisPolicy `json:"policy"`

	GenesisTime string            `json:"genesis_time,omitempty"`
	Validators  []validatorConfig `json:"validators,omitempty"`
	Accounts    map[string]string `json:"accounts,omitempty"`
	Peers       []string          `json:"peers,omitempty"`
	P2PListen   string            `json:"p2p_listen,omitempty"`
	// Solo redes de prueba: saldos del génesis ("nint1…": "1000unint"). La cadena los rechaza si la
	// tesorería es gobernada.
	TestBalances map[string]string `json:"test_balances,omitempty"`
	// Continuación de una cadena anterior (cambio de prefijo): estado exportado con `nintred exportar`
	// ({"url": "https://nint.ch/…", "sha256"}) y la altura en que sigue (la exportada + 1).
	InitialState  *stateRef `json:"estado_inicial,omitempty"`
	InitialHeight int64     `json:"initial_height,omitempty"`
}

type stateRef struct {
	URL    string `json:"url"`
	SHA256 string `json:"sha256"`
}

type validatorConfig struct {
	Name   string `json:"name"`
	PubKey string `json:"pub_key"`
	Power  int64  `json:"power"`
}

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "uso: nintred run|settle|status|identidad|pesos|api|exportar ...")
		os.Exit(2)
	}
	fs := flag.NewFlagSet(os.Args[1], flag.ExitOnError)
	home := fs.String("home", "", "directorio de la red")
	config := fs.String("config", "", "red.json")
	packet := fs.String("packet", "", "paquete.json certificado")
	port := fs.Int("rpc-port", 27757, "puerto RPC local")
	apiPort := fs.Int("api-port", 0, "con run: API REST para monederos (Keplr) en 127.0.0.1; 0 = apagada")
	epoca := fs.Uint64("epoca", 0, "con generador: época de la que se pregunta la versión activa")
	salida := fs.String("salida", "", "con exportar: fichero del estado exportado")
	prefijoViejo := fs.String("prefijo-viejo", "cosmos", "con exportar: prefijo de las direcciones de la cadena exportada")
	_ = fs.Parse(os.Args[2:])
	if *home == "" && os.Args[1] != "api" {
		fmt.Fprintln(os.Stderr, "--home es obligatorio")
		os.Exit(2)
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	var err error
	switch os.Args[1] {
	case "run":
		err = run(ctx, *home, *config, *port, *apiPort)
	case "settle":
		err = settle(ctx, *home, *packet, *port)
	case "status":
		err = status(ctx, *home, *port)
	case "identidad":
		err = identidad(*home)
	case "api":
		err = walletAPI(ctx, *port, *apiPort)
	case "pesos":
		err = pesos(ctx, *home, *config, *port)
	case "generador":
		err = generador(ctx, *epoca, *port)
	case "software":
		err = software(ctx, *epoca, *port)
	case "exportar":
		err = exportar(*home, *config, *salida, *prefijoViejo)
	default:
		err = errors.New("orden desconocida")
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func loadConfig(home, path string) (redConfig, error) {
	var c redConfig
	saved := filepath.Join(home, "config", "red.json")
	if path == "" {
		path = saved
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		return c, err
	}
	if err := json.Unmarshal(raw, &c); err != nil {
		return c, err
	}
	if c.ChainID == "" || c.Network == "" || c.Threshold < 1 || c.Threshold > len(c.Committee) || len(c.Nodes) == 0 {
		return c, errors.New("red.json incompleto")
	}
	slices.Sort(c.Committee)
	for i, k := range c.Committee {
		if b, err := hex.DecodeString(k); err != nil || len(b) != 32 || (i > 0 && c.Committee[i-1] == k) {
			return c, errors.New("clave de comité inválida o repetida")
		}
	}
	if len(c.Validators) > 0 {
		if _, err := time.Parse(time.RFC3339, c.GenesisTime); err != nil {
			return c, errors.New("red con varios validadores: falta genesis_time (RFC 3339)")
		}
		for _, v := range c.Validators {
			b, err := base64.StdEncoding.DecodeString(v.PubKey)
			if err != nil || len(b) != ed25519.PublicKeySize || v.Power < 1 {
				return c, errors.New("validador con clave o poder inválidos: " + v.Name)
			}
		}
		for _, l := range append([]string{"relayer"}, mapsValues(c.Nodes)...) {
			if _, err := sdk.AccAddressFromBech32(c.Accounts[l]); err != nil {
				return c, errors.New("red con varios validadores: falta la cuenta de " + l)
			}
		}
	}
	if old, err := os.ReadFile(saved); err == nil && path != saved {
		var prev redConfig
		if json.Unmarshal(old, &prev) != nil || prev.ChainID != c.ChainID || prev.Threshold != c.Threshold || !slices.Equal(prev.Committee, c.Committee) {
			return c, errors.New("la red ya existe con otra configuración")
		}
	}
	return c, nil
}

func mapsValues(m map[string]string) (out []string) {
	for _, v := range m {
		out = append(out, v)
	}
	sort.Strings(out)
	return out
}

// identidad crea (si faltan) las claves de este equipo y muestra lo que hay que poner en red.json.
func identidad(home string) error {
	conf := cfg.DefaultConfig().SetRoot(home)
	cfg.EnsureRoot(home)
	pv := privval.LoadOrGenFilePV(conf.PrivValidatorKeyFile(), conf.PrivValidatorStateFile())
	nodeKey, err := p2p.LoadOrGenNodeKey(conf.NodeKeyFile())
	if err != nil {
		return err
	}
	pub, err := pv.GetPubKey()
	if err != nil {
		return err
	}
	relayer, err := key(filepath.Join(home, "config", "cuenta-relayer.key"))
	if err != nil {
		return err
	}
	// pop: prueba de que este equipo tiene la clave de consenso, para pedir ser validador después del
	// génesis (validators.go). La app del nodo la copia en su petición firmada.
	pubHex := hex.EncodeToString(pub.Bytes())
	pop, err := pv.Key.PrivKey.Sign(nint.ValidatorPopMessage(pubHex))
	if err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]string{"pub_key": base64.StdEncoding.EncodeToString(pub.Bytes()),
		"pub_key_hex": pubHex, "pop": hex.EncodeToString(pop),
		"node_id": string(nodeKey.ID()), "cuenta_relayer": sdk.AccAddress(relayer.PubKey().Address()).String()})
}

func key(path string) (*secp256k1.PrivKey, error) {
	raw, err := os.ReadFile(path)
	if err == nil {
		if len(raw) != 32 {
			return nil, errors.New("clave de cuenta con longitud incorrecta")
		}
		return &secp256k1.PrivKey{Key: raw}, nil
	}
	if !errors.Is(err, os.ErrNotExist) {
		return nil, err
	}
	k := secp256k1.GenPrivKey()
	return k, os.WriteFile(path, k.Key, 0o600)
}

func run(ctx context.Context, home, configPath string, port, apiPort int) error {
	c, err := loadConfig(home, configPath)
	if err != nil {
		return err
	}
	conf := cfg.DefaultConfig().SetRoot(home)
	cfg.EnsureRoot(home)
	raw, _ := json.MarshalIndent(c, "", " ")
	if err := os.WriteFile(filepath.Join(home, "config", "red.json"), raw, 0o644); err != nil {
		return err
	}
	conf.ProxyApp = ""
	conf.RPC.ListenAddress = fmt.Sprintf("tcp://127.0.0.1:%d", port)
	conf.RPC.TimeoutBroadcastTxCommit = 10 * time.Second
	// Cada liquidación lleva hoy toda la historia certificada y crece con cada época: los límites por
	// defecto (1 MB por transacción y por petición RPC) se alcanzarían en pocos días de épocas de 20 min.
	// Margen hasta el tope del bloque (21 MB del génesis) mientras llegan los paquetes de una sola época.
	conf.Mempool.MaxTxBytes = 20 << 20
	conf.RPC.MaxBodyBytes = 64 << 20
	conf.P2P.ListenAddress = "tcp://127.0.0.1:0"
	conf.P2P.PexReactor = false
	multi := len(c.Validators) > 0
	if multi {
		conf.P2P.ListenAddress = c.P2PListen
		if conf.P2P.ListenAddress == "" {
			conf.P2P.ListenAddress = "tcp://0.0.0.0:26656"
		}
		conf.P2P.PersistentPeers = strings.Join(c.Peers, ",")
		conf.P2P.AllowDuplicateIP = true
		conf.P2P.AddrBookStrict = false
	}
	conf.Consensus.CreateEmptyBlocks = true
	conf.Consensus.CreateEmptyBlocksInterval = 30 * time.Second
	conf.TxIndex.Indexer = "kv"

	relayer, err := key(filepath.Join(home, "config", "cuenta-relayer.key"))
	if err != nil {
		return err
	}
	accounts := []sdk.AccAddress{sdk.AccAddress(relayer.PubKey().Address())}
	if multi {
		accounts[0] = sdk.MustAccAddressFromBech32(c.Accounts["relayer"])
	}
	auditors := map[string]sdk.AccAddress{}
	labels := map[string]string{"relayer": accounts[0].String()}
	nodes := make([]string, 0, len(c.Nodes))
	for n := range c.Nodes {
		nodes = append(nodes, n)
	}
	sort.Strings(nodes)
	for _, n := range nodes {
		var a sdk.AccAddress
		if multi {
			a = sdk.MustAccAddressFromBech32(c.Accounts[c.Nodes[n]])
		} else {
			k, err := key(filepath.Join(home, "config", "cuenta-"+c.Nodes[n]+".key"))
			if err != nil {
				return err
			}
			a = sdk.AccAddress(k.PubKey().Address())
		}
		auditors[n], labels[c.Nodes[n]] = a, a.String()
		accounts = append(accounts, a)
	}
	policy := c.Policy
	policy.Committee, policy.Threshold = c.Committee, c.Threshold
	// genesis_borrowers admite etiquetas de nodo ("mac", "servidor"…): se cambian por su cuenta.
	borrowers := make([]string, len(policy.GenesisBorrowers))
	for i, g := range policy.GenesisBorrowers {
		if a, ok := labels[g]; ok && g != "relayer" {
			g = a
		}
		borrowers[i] = g
	}
	policy.GenesisBorrowers = borrowers
	// genesis_referrals también admite etiquetas ({"luis": "mac"}: luis es invitado de mac).
	if len(policy.GenesisReferrals) > 0 {
		refs := map[string]string{}
		for inv, by := range policy.GenesisReferrals {
			if a, ok := labels[inv]; ok && inv != "relayer" {
				inv = a
			}
			if a, ok := labels[by]; ok && by != "relayer" {
				by = a
			}
			refs[inv] = by
		}
		policy.GenesisReferrals = refs
	}
	state := map[string]any{"nint_policy": policy}
	if c.InitialState != nil {
		raw, err := initialState(home, *c.InitialState)
		if err != nil {
			return err
		}
		state = map[string]any{"nint_importado": json.RawMessage(raw)}
	}
	if len(c.TestBalances) > 0 {
		state["test_balances"] = c.TestBalances
	}
	appState, err := json.Marshal(state)
	if err != nil {
		return err
	}
	if multi {
		if err := archiveOldChain(home, conf, c); err != nil {
			return err
		}
	}
	db, err := dbm.NewGoLevelDB("app", filepath.Join(home, "data"), nil)
	if err != nil {
		return err
	}
	defer db.Close()
	app, err := nint.NewDevnetApp(db, c.ChainID, c.Network, committeeKeys(c.Committee), c.Threshold, nint.Head{Height: 0, Tip: "genesis"}, auditors, accounts)
	if err != nil {
		return err
	}
	pv := privval.LoadOrGenFilePV(conf.PrivValidatorKeyFile(), conf.PrivValidatorStateFile())
	nodeKey, err := p2p.LoadOrGenNodeKey(conf.NodeKeyFile())
	if err != nil {
		return err
	}
	if _, err := os.Stat(conf.GenesisFile()); errors.Is(err, os.ErrNotExist) && multi {
		// Todos los validadores escriben el mismo génesis a partir del mismo red.json.
		t, _ := time.Parse(time.RFC3339, c.GenesisTime)
		genesis := cmttypes.GenesisDoc{ChainID: c.ChainID, GenesisTime: t.UTC(), AppState: appState,
			ConsensusParams: cmttypes.DefaultConsensusParams(), InitialHeight: c.InitialHeight}
		for _, v := range c.Validators {
			b, _ := base64.StdEncoding.DecodeString(v.PubKey)
			genesis.Validators = append(genesis.Validators, cmttypes.GenesisValidator{Name: v.Name, PubKey: cmted25519.PubKey(b), Power: v.Power})
		}
		if err := genesis.SaveAs(conf.GenesisFile()); err != nil {
			return err
		}
	} else if errors.Is(err, os.ErrNotExist) {
		pub, err := pv.GetPubKey()
		if err != nil {
			return err
		}
		genesis := cmttypes.GenesisDoc{ChainID: c.ChainID, GenesisTime: time.Now().UTC(), AppState: appState,
			ConsensusParams: cmttypes.DefaultConsensusParams(), Validators: []cmttypes.GenesisValidator{{PubKey: pub, Power: 10}}}
		if err := genesis.SaveAs(conf.GenesisFile()); err != nil {
			return err
		}
	}
	// API para monederos: las consultas pasan por el RPC local del propio nodo.
	var walletAPI *http.Server
	if apiPort > 0 {
		rpcClient, err := rpc.New(fmt.Sprintf("http://127.0.0.1:%d", port), "/websocket")
		if err != nil {
			return err
		}
		h, err := nint.WalletAPIHandler(ctx, nint.ClientContext(rpcClient, c.ChainID))
		if err != nil {
			return err
		}
		walletAPI = &http.Server{Addr: fmt.Sprintf("127.0.0.1:%d", apiPort), Handler: h, ReadHeaderTimeout: 10 * time.Second}
	}
	n, err := node.NewNodeWithContext(ctx, conf, pv, nodeKey, proxy.NewLocalClientCreator(server.NewCometABCIWrapper(app)),
		node.DefaultGenesisDocProviderFunc(conf), cfg.DefaultDBProvider, node.DefaultMetricsProvider(conf.Instrumentation), cmtlog.NewNopLogger())
	if err != nil {
		return err
	}
	if err := n.Start(); err != nil {
		return err
	}
	defer func() { _ = n.Stop(); n.Wait() }()
	if walletAPI != nil {
		go func() { _ = walletAPI.ListenAndServe() }()
		defer walletAPI.Close()
	}
	_ = json.NewEncoder(os.Stdout).Encode(map[string]any{"chain_id": c.ChainID, "rpc": fmt.Sprintf("http://127.0.0.1:%d", port), "cuentas": labels})
	<-ctx.Done()
	return nil
}

func committeeKeys(hexes []string) (out []ed25519.PublicKey) {
	for _, h := range hexes {
		b, _ := hex.DecodeString(h)
		out = append(out, b)
	}
	return out
}

func settle(ctx context.Context, home, packetPath string, port int) error {
	c, err := loadConfig(home, "")
	if err != nil {
		return err
	}
	packet, err := os.ReadFile(packetPath)
	if err != nil || len(packet) == 0 || len(packet) > 1<<20 {
		return errors.New("paquete ausente o de tamaño inválido")
	}
	relayer, err := key(filepath.Join(home, "config", "cuenta-relayer.key"))
	if err != nil {
		return err
	}
	from := sdk.AccAddress(relayer.PubKey().Address())
	client, err := rpc.New(fmt.Sprintf("http://127.0.0.1:%d", port), "/websocket")
	if err != nil {
		return err
	}
	q, err := client.ABCIQuery(ctx, "/cosmos.auth.v1beta1.Query/Account", mustMarshal(&authtypes.QueryAccountRequest{Address: from.String()}))
	if err != nil || q.Response.Code != 0 {
		return fmt.Errorf("consulta de cuenta: %v %s", err, q.Response.Log)
	}
	var resp authtypes.QueryAccountResponse
	if err := resp.Unmarshal(q.Response.Value); err != nil {
		return err
	}
	var acc authtypes.BaseAccount
	if err := acc.Unmarshal(resp.Account.Value); err != nil {
		return err
	}
	txConfig := nint.TxConfigForClients()
	raw, err := nint.SignTx(ctx, txConfig, relayer, c.ChainID, acc.AccountNumber, acc.Sequence,
		&nint.MsgSettleEpoch{Submitter: from.String(), CertifiedExport: packet})
	if err != nil {
		return err
	}
	res, err := client.BroadcastTxCommit(ctx, raw)
	if err != nil {
		return err
	}
	out := map[string]any{"altura": res.Height, "hash": res.Hash.String(), "check": res.CheckTx.Code, "codigo": res.TxResult.Code, "log": res.TxResult.Log}
	_ = json.NewEncoder(os.Stdout).Encode(out)
	if res.CheckTx.Code != 0 || res.TxResult.Code != 0 {
		return errors.New("liquidación rechazada")
	}
	return nil
}

func status(ctx context.Context, home string, port int) error {
	c, err := loadConfig(home, "")
	if err != nil {
		return err
	}
	client, err := rpc.New(fmt.Sprintf("http://127.0.0.1:%d", port), "/websocket")
	if err != nil {
		return err
	}
	saldos := map[string]string{}
	labels := map[string]string{"relayer": "relayer"}
	for _, l := range c.Nodes {
		labels[l] = l
	}
	for l := range labels {
		k, err := key(filepath.Join(home, "config", "cuenta-"+l+".key"))
		if err != nil {
			return err
		}
		a := sdk.AccAddress(k.PubKey().Address())
		q, err := client.ABCIQuery(ctx, "/cosmos.bank.v1beta1.Query/Balance", mustMarshal(&banktypes.QueryBalanceRequest{Address: a.String(), Denom: nint.Denom}))
		if err != nil {
			return err
		}
		var r banktypes.QueryBalanceResponse
		if err := r.Unmarshal(q.Response.Value); err != nil {
			return err
		}
		saldos[l] = r.Balance.Amount.String()
	}
	q, err := client.ABCIQuery(ctx, "/cosmos.bank.v1beta1.Query/SupplyOf", mustMarshal(&banktypes.QuerySupplyOfRequest{Denom: nint.Denom}))
	if err != nil {
		return err
	}
	var s banktypes.QuerySupplyOfResponse
	if err := s.Unmarshal(q.Response.Value); err != nil {
		return err
	}
	st, err := client.Status(ctx)
	if err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"bloque": st.SyncInfo.LatestBlockHeight, "saldos": saldos, "oferta": s.Amount.Amount.String()})
}

func mustMarshal(m interface{ Marshal() ([]byte, error) }) []byte {
	b, err := m.Marshal()
	if err != nil {
		panic(err)
	}
	return b
}

// pesos imprime el peso de voto de cada cuenta (depósito propio + préstamos del génesis no devueltos)
// y la cuenta de cada nodo conocido, leídos del estado de la cadena. Lo usa el preparador de épocas
// para recontar escaladas con los mismos números que la cadena.
func pesos(ctx context.Context, home, config string, port int) error {
	c, err := loadConfig(home, config)
	if err != nil {
		return err
	}
	client, err := rpc.New(fmt.Sprintf("http://127.0.0.1:%d", port), "/websocket")
	if err != nil {
		return err
	}
	raw := map[string][]byte{}
	for _, prefix := range []byte{15, 11, 6} {
		q, err := client.ABCIQuery(ctx, "/store/nint/subspace", []byte{prefix})
		if err != nil {
			return err
		}
		if q.Response.Code != 0 {
			return errors.New(q.Response.Log)
		}
		if err := readPairs(q.Response.Value, raw); err != nil {
			return err
		}
	}
	cuentas := map[string]uint64{}
	for a, w := range nint.VoteWeightsFromRaw(raw) {
		cuentas[hex.EncodeToString([]byte(a))] = w
	}
	nodos := map[string]string{}
	multi := len(c.Validators) > 0
	for n, l := range c.Nodes {
		var a sdk.AccAddress
		if multi {
			a, err = sdk.AccAddressFromBech32(c.Accounts[l])
		} else {
			var k *secp256k1.PrivKey
			k, err = key(filepath.Join(home, "config", "cuenta-"+l+".key"))
			if err == nil {
				a = sdk.AccAddress(k.PubKey().Address())
			}
		}
		if err != nil {
			return err
		}
		nodos[n] = hex.EncodeToString(a)
	}
	for k, v := range raw { // vínculos de cuenta (reclamos y BindAuditor) mandan
		if len(k) == 33 && k[0] == 6 {
			nodos[hex.EncodeToString([]byte(k[1:]))] = hex.EncodeToString(v)
		}
	}
	out, err := json.MarshalIndent(map[string]any{"cuentas": cuentas, "nodos": nodos}, "", "  ")
	if err != nil {
		return err
	}
	fmt.Println(string(out))
	return nil
}

// readPairs lee la respuesta de /store/<nombre>/subspace: Pairs{repeated Pair{bytes key=1; bytes value=2} = 1}.
// generador imprime la versión del generador activa en la época y la última humana.
func generador(ctx context.Context, epoca uint64, port int) error {
	client, err := rpc.New(fmt.Sprintf("http://127.0.0.1:%d", port), "/websocket")
	if err != nil {
		return err
	}
	raw := map[string][]byte{}
	for _, prefix := range []byte{7, 31} {
		q, err := client.ABCIQuery(ctx, "/store/nint/subspace", []byte{prefix})
		if err != nil {
			return err
		}
		if q.Response.Code != 0 {
			return errors.New(q.Response.Log)
		}
		if err := readPairs(q.Response.Value, raw); err != nil {
			return err
		}
	}
	activa, humana := nint.GeneratorFromRaw(raw, epoca)
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"epoca": epoca, "activa": activa, "humana": humana})
}

// software imprime el motor de inferencia activo en la época y las versiones aprobadas de la app.
func software(ctx context.Context, epoca uint64, port int) error {
	client, err := rpc.New(fmt.Sprintf("http://127.0.0.1:%d", port), "/websocket")
	if err != nil {
		return err
	}
	raw := map[string][]byte{}
	for _, prefix := range []byte{7, 33} {
		q, err := client.ABCIQuery(ctx, "/store/nint/subspace", []byte{prefix})
		if err != nil {
			return err
		}
		if q.Response.Code != 0 {
			return errors.New(q.Response.Log)
		}
		if err := readPairs(q.Response.Value, raw); err != nil {
			return err
		}
	}
	return json.NewEncoder(os.Stdout).Encode(nint.SoftwareFromRaw(raw, epoca))
}

func readPairs(b []byte, out map[string][]byte) error {
	field := func(b []byte) (protowire.Number, []byte, []byte, error) {
		num, typ, n := protowire.ConsumeTag(b)
		if n < 0 || typ != protowire.BytesType {
			return 0, nil, nil, errors.New("respuesta de subspace inesperada")
		}
		v, m := protowire.ConsumeBytes(b[n:])
		if m < 0 {
			return 0, nil, nil, errors.New("respuesta de subspace cortada")
		}
		return num, v, b[n+m:], nil
	}
	for len(b) > 0 {
		num, pair, rest, err := field(b)
		if err != nil {
			return err
		}
		b = rest
		if num != 1 {
			continue
		}
		var k, v []byte
		for len(pair) > 0 {
			n, x, r, err := field(pair)
			if err != nil {
				return err
			}
			pair = r
			if n == 1 {
				k = x
			} else if n == 2 {
				v = x
			}
		}
		out[string(k)] = v
	}
	return nil
}

// walletAPI sirve la API para monederos junto a un nodo que ya está en marcha (no toca la cadena).
func walletAPI(ctx context.Context, port, apiPort int) error {
	if apiPort <= 0 {
		return errors.New("--api-port es obligatorio")
	}
	rpcClient, err := rpc.New(fmt.Sprintf("http://127.0.0.1:%d", port), "/websocket")
	if err != nil {
		return err
	}
	st, err := rpcClient.Status(ctx)
	if err != nil {
		return err
	}
	h, err := nint.WalletAPIHandler(ctx, nint.ClientContext(rpcClient, st.NodeInfo.Network))
	if err != nil {
		return err
	}
	rpcProxy, err := nint.RPCProxyHandler(fmt.Sprintf("http://127.0.0.1:%d", port))
	if err != nil {
		return err
	}
	mux := http.NewServeMux()
	mux.Handle("/rpc", rpcProxy)
	mux.Handle("/rpc/", rpcProxy)
	mux.Handle("/", h)
	srv := &http.Server{Addr: fmt.Sprintf("127.0.0.1:%d", apiPort), Handler: mux, ReadHeaderTimeout: 10 * time.Second}
	go func() { <-ctx.Done(); _ = srv.Close() }()
	if err := srv.ListenAndServe(); !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	return nil
}

// initialState: el estado exportado de la cadena anterior. Se guarda en config/estado-inicial.json; si no
// está, se baja de nint.ch (o se lee de una ruta local, en los ensayos) y se comprueba su huella.
func initialState(home string, ref stateRef) ([]byte, error) {
	path := filepath.Join(home, "config", "estado-inicial.json")
	check := func(b []byte) bool {
		h := sha256.Sum256(b)
		return hex.EncodeToString(h[:]) == strings.ToLower(ref.SHA256)
	}
	if b, err := os.ReadFile(path); err == nil && check(b) {
		return b, nil
	}
	var b []byte
	switch {
	case strings.HasPrefix(ref.URL, "https://nint.ch/"):
		r, err := http.Get(ref.URL)
		if err != nil {
			return nil, err
		}
		defer r.Body.Close()
		if r.StatusCode != http.StatusOK {
			return nil, fmt.Errorf("estado inicial: %s", r.Status)
		}
		if b, err = io.ReadAll(io.LimitReader(r.Body, 1<<30)); err != nil {
			return nil, err
		}
	case strings.HasPrefix(ref.URL, "/"):
		var err error
		if b, err = os.ReadFile(ref.URL); err != nil {
			return nil, err
		}
	default:
		return nil, errors.New("url del estado inicial no admitida (solo https://nint.ch/)")
	}
	if !check(b) {
		return nil, errors.New("huella del estado inicial distinta")
	}
	return b, os.WriteFile(path, b, 0o644)
}

// archiveOldChain: si el génesis guardado es de otra cadena (otra hora de génesis u otra altura de
// partida), aparta data/ y genesis.json a archivo-<hora>/ para arrancar la nueva. No borra nada, y deja
// en su sitio el último voto del validador (priv_validator_state.json) para no firmar dos veces.
func archiveOldChain(home string, conf *cfg.Config, c redConfig) error {
	old, err := cmttypes.GenesisDocFromFile(conf.GenesisFile())
	if err != nil {
		return nil // no hay génesis guardado: se crea más abajo
	}
	t, _ := time.Parse(time.RFC3339, c.GenesisTime)
	want := c.InitialHeight
	if want == 0 {
		want = 1
	}
	have := old.InitialHeight
	if have == 0 {
		have = 1
	}
	if old.GenesisTime.Equal(t.UTC()) && have == want {
		return nil
	}
	dir := filepath.Join(home, "archivo-"+old.GenesisTime.UTC().Format("20060102T150405Z"))
	if _, err := os.Stat(dir); err == nil {
		return fmt.Errorf("ya existe %s", dir)
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	if err := os.Rename(conf.GenesisFile(), filepath.Join(dir, "genesis.json")); err != nil {
		return err
	}
	data := filepath.Join(home, "data")
	if err := os.Rename(data, filepath.Join(dir, "data")); err != nil {
		return err
	}
	if err := os.MkdirAll(data, 0o700); err != nil {
		return err
	}
	if b, err := os.ReadFile(filepath.Join(dir, "data", "priv_validator_state.json")); err == nil {
		if err := os.WriteFile(conf.PrivValidatorStateFile(), b, 0o600); err != nil {
			return err
		}
	}
	fmt.Fprintln(os.Stderr, "cadena anterior apartada en", dir)
	return nil
}

// exportar: el estado de la cadena parada (sin el validador en marcha), con las direcciones pasadas a
// nint1…, para el génesis de la continuación. Imprime la altura, el app_hash y la huella del fichero.
func exportar(home, configPath, salida, from string) error {
	if salida == "" {
		return errors.New("--salida es obligatorio")
	}
	// La configuración de la cadena vieja aún tiene direcciones cosmos1…: aquí solo hacen falta su
	// identificador, su red y su comité, sin comprobar las cuentas.
	if configPath == "" {
		configPath = filepath.Join(home, "config", "red.json")
	}
	raw, err := os.ReadFile(configPath)
	if err != nil {
		return err
	}
	var c redConfig
	if err := json.Unmarshal(raw, &c); err != nil || c.ChainID == "" {
		return errors.New("red.json ilegible")
	}
	db, err := dbm.NewGoLevelDB("app", filepath.Join(home, "data"), nil)
	if err != nil {
		return err
	}
	defer db.Close()
	app, err := nint.NewDevnetApp(db, c.ChainID, c.Network, committeeKeys(c.Committee), c.Threshold,
		nint.Head{Height: 0, Tip: "genesis"}, map[string]sdk.AccAddress{}, nil)
	if err != nil {
		return err
	}
	st, err := nint.ExportState(app, from)
	if err != nil {
		return err
	}
	b, err := json.Marshal(st)
	if err != nil {
		return err
	}
	if err := os.WriteFile(salida, b, 0o644); err != nil {
		return err
	}
	h := sha256.Sum256(b)
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"altura": st.Height, "app_hash": st.AppHash,
		"sha256": hex.EncodeToString(h[:]), "bytes": len(b)})
}
