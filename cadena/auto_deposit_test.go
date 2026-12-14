package settlement

import (
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"testing"

	sdk "github.com/cosmos/cosmos-sdk/types"
)

// Depósito de arranque automático: la cadena lo concede sola, sin MsgRequestLoan, a los nodos del
// génesis y a cada nodo que entra después; el 29 % se aparta desde el primer pago; el préstamo sigue
// a la cuenta reclamada sin dar un segundo; y dos nodos del mismo dueño comparten un solo depósito.
func TestAutomaticStarterDeposit(t *testing.T) {
	const L = 1000
	ctx, engine, bank := testEngine(t, "nint-auto-deposit")
	pub, priv, err := ed25519.GenerateKey(nil)
	must(t, err)
	engine.Network = "auto-deposit"
	newNode := func() (string, ed25519.PrivateKey) {
		p, k, err := ed25519.GenerateKey(nil)
		must(t, err)
		return hex.EncodeToString(p), k
	}
	gen, _ := newNode()
	genAcct := sdk.AccAddress([]byte("genesis-node-acct-01"))
	engine.Accounts[gen] = genAcct
	engine.Accounts["relayer"] = sdk.AccAddress([]byte("relayer-account-0001"))
	invited := sdk.AccAddress([]byte("invited-operator-001"))
	must(t, engine.Init(ctx, Head{Height: 0, Tip: "genesis"}))
	must(t, engine.initPolicy(ctx, GenesisPolicy{Committee: []string{hex.EncodeToString(pub)}, Threshold: 1,
		BridgeFund: 3 * L, LoanUnint: L, PhiBps: 2900, AutoDeposit: true, GenesisBorrowers: []string{invited.String()}}))
	// Un operador invitado sin nodo en el génesis ya tiene depósito y voto desde el primer bloque.
	if l, live := engine.LoanOf(ctx, invited); !live || !l.Genesis || engine.VoteWeight(ctx, invited) != L {
		t.Fatalf("invited operator without deposit or vote: %+v %v %d", l, live, engine.VoteWeight(ctx, invited))
	}

	// Génesis: el nodo con cuenta propia ya tiene su depósito; la etiqueta "relayer" no es un nodo.
	if l, live := engine.LoanOf(ctx, genAcct); !live || l.Granted != L || l.Virtual {
		t.Fatalf("genesis node without deposit: %+v %v", l, live)
	}
	if _, live := engine.LoanOf(ctx, engine.Accounts["relayer"]); live {
		t.Fatal("relayer label got a deposit")
	}

	height := 0
	settle := func(credits map[string]int64, cases []string, claims []map[string]string, fines ...map[string]int64) {
		t.Helper()
		height++
		var total int64
		for _, c := range credits {
			total += c
		}
		cs := make([]any, len(cases))
		for i, n := range cases {
			cs[i] = map[string]any{"node": n}
		}
		prev := "genesis"
		if height > 1 {
			prev = fmt.Sprintf("epoch-%d", height-1)
		}
		tip := fmt.Sprintf("epoch-%d", height)
		chain, err := json.Marshal(map[string]any{
			"epochs": []any{map[string]any{"manifest": map[string]any{"epoch": height, "network": engine.Network,
				"previous": prev, "asset_id": "nint-test-credit-v1", "credit_cap": total, "model_cases": cs}}},
			"result": map[string]any{"chain_tip": tip, "epochs": []any{map[string]any{"epoch": height,
				"history_sha256": tip, "credits": credits, "claims": claims, "fines": fineMap(fines)}}},
		})
		must(t, err)
		hash := sha256.Sum256(chain)
		cp, err := json.Marshal(map[string]any{"height": height, "tip": tip, "network": engine.Network,
			"export_sha256": hex.EncodeToString(hash[:])})
		must(t, err)
		must(t, engine.Apply(ctx, CertifiedExport{Checkpoint: cp, Chain: chain,
			Signature: hex.EncodeToString(ed25519.Sign(priv, append([]byte(domain), cp...)))}))
	}

	// Un nodo de alta abierta entra y cobra: depósito del fondo y el 29 % apartado ya en el primer pago.
	a, aPriv := newNode()
	derived := NodeAccount(a)
	settle(map[string]int64{a: 1000}, []string{a}, nil)
	if l, live := engine.LoanOf(ctx, derived); !live || l.Granted != L || l.Virtual || l.Repaid != 290 {
		t.Fatalf("open node deposit: %+v %v", l, live)
	}
	if b := bank.GetBalance(ctx, derived, Denom).Amount.Int64(); b != 710 {
		t.Fatalf("open node balance %d, want 710", b)
	}
	// Un nodo asignado que aún no cobra también lo recibe; el fondo ya no alcanza: virtual.
	b, _ := newNode()
	settle(map[string]int64{a: 100}, []string{a, b}, nil)
	if l, live := engine.LoanOf(ctx, NodeAccount(b)); !live || l.Granted != L || !l.Virtual {
		t.Fatalf("assigned node deposit: %+v %v", l, live)
	}

	// A reclama su cuenta: el préstamo pasa con lo devuelto y no se concede otro.
	wallet := sdk.AccAddress([]byte("owner-wallet-000001"))
	proof := ed25519.Sign(aPriv, bindingMessage(ctx.ChainID(), a, wallet.String()))
	settle(map[string]int64{a: 100}, []string{a}, []map[string]string{{"node": a, "account": wallet.String(), "proof": hex.EncodeToString(proof)}})
	l, live := engine.LoanOf(ctx, wallet)
	if !live || l.Granted != L || l.Repaid != 290+29+29 {
		t.Fatalf("claimed loan: %+v %v", l, live)
	}
	if _, live := engine.LoanOf(ctx, derived); live {
		t.Fatal("derived account got a second deposit after the claim")
	}

	// Otro nodo del mismo dueño reclama la misma cuenta: un solo depósito por cuenta; lo prestado de C
	// vuelve al fondo, y la reclamación no falla.
	c, cPriv := newNode()
	settle(map[string]int64{c: 1000}, []string{c}, nil)
	freeBefore := engine.FundFree(ctx)
	cl, _ := engine.LoanOf(ctx, NodeAccount(c))
	proof = ed25519.Sign(cPriv, bindingMessage(ctx.ChainID(), c, wallet.String()))
	settle(map[string]int64{c: 100}, []string{c}, []map[string]string{{"node": c, "account": wallet.String(), "proof": hex.EncodeToString(proof)}})
	if got := engine.rewardAccount(ctx, c); !got.Equals(wallet) {
		t.Fatal("second node of the same owner could not claim")
	}
	if l2, _ := engine.LoanOf(ctx, wallet); l2.Granted != L {
		t.Fatalf("shared account loan changed: %+v", l2)
	}
	if _, live := engine.LoanOf(ctx, NodeAccount(c)); live {
		t.Fatal("derived account of C kept a loan")
	}
	if !cl.Virtual && engine.FundFree(ctx) <= freeBefore {
		t.Fatal("C's borrowed part did not return to the fund")
	}
	// Lo que C ya había devuelto (290 + 29) cuenta para completar el depósito de la cartera.
	if l2, _ := engine.LoanOf(ctx, wallet); l2.Repaid != 290+29+29+290+29 {
		t.Fatalf("C's own deposit does not count for the shared deposit: %+v", l2)
	}

	// Con depósito propio parcial, solo se presta lo que falta; con L o más, nada.
	d, _ := newNode()
	setU(ctx.KVStore(engine.Store), ownDepositKey(NodeAccount(d)), 400)
	e, _ := newNode()
	setU(ctx.KVStore(engine.Store), ownDepositKey(NodeAccount(e)), L)
	settle(map[string]int64{}, []string{d, e}, nil)
	if l, live := engine.LoanOf(ctx, NodeAccount(d)); !live || l.Granted != L || l.Repaid != 400 || l.Deposit() != L {
		t.Fatalf("partial own deposit: %+v %v", l, live)
	}
	if _, live := engine.LoanOf(ctx, NodeAccount(e)); live {
		t.Fatal("node with full own deposit got a loan")
	}
	// Una multa alcanza todo el depósito, también lo que ya era suyo: D tiene 400 propios + 600 prestados.
	settle(map[string]int64{}, nil, nil, map[string]int64{d: 900})
	if l, _ := engine.LoanOf(ctx, NodeAccount(d)); l.Fines != 900 || l.Deposit() != 100 {
		t.Fatalf("fine did not reach the whole deposit: %+v", l)
	}
	// Multado sin trabajo asignado ni pago, y sin depósito aún: se le concede y la multa le cuesta.
	f, _ := newNode()
	settle(map[string]int64{}, nil, nil, map[string]int64{f: 300})
	if l, live := engine.LoanOf(ctx, NodeAccount(f)); !live || l.Fines != 300 {
		t.Fatalf("fined newcomer: %+v %v", l, live)
	}
	if !engine.checkBridge(ctx.KVStore(engine.Store)) {
		t.Fatal("bridge invariant failed")
	}
}

func fineMap(f []map[string]int64) map[string]int64 {
	if len(f) == 0 {
		return map[string]int64{}
	}
	return f[0]
}

// Sin "auto_deposit" (el piloto), la cadena no concede nada sola.
func TestNoAutomaticDepositWithoutPolicy(t *testing.T) {
	ctx, engine, _ := testEngine(t, "nint-no-auto")
	node := "3b6a27bcceb6a42d62a3a8d02a6f0d73653215771de243a63ac048a18b59da29"
	acct := sdk.AccAddress([]byte("genesis-node-acct-02"))
	engine.Accounts[node] = acct
	must(t, engine.initPolicy(ctx, GenesisPolicy{Committee: []string{node}, Threshold: 1,
		BridgeFund: 1000, LoanUnint: 1000, PhiBps: 2900}))
	engine.autoDeposits(ctx, []string{node, hex.EncodeToString(make([]byte, 32))})
	if _, live := engine.LoanOf(ctx, acct); live {
		t.Fatal("deposit granted without auto_deposit")
	}
	if err := engine.initPolicy(ctx, GenesisPolicy{Committee: []string{node}, Threshold: 1, AutoDeposit: true}); err == nil {
		t.Fatal("auto_deposit accepted without loan_unint")
	}
}
