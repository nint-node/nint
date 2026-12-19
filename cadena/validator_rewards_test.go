package settlement

import (
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"testing"

	abci "github.com/cometbft/cometbft/abci/types"
	cmtcrypto "github.com/cometbft/cometbft/proto/tendermint/crypto"
)

// El 5 % de cada época va a los validadores que firmaron al menos el 90 % de los bloques, a partes
// iguales y a su nodo; sale de los créditos de la época (no se acuña más) y, si nadie cumple, no se aparta nada.
func TestValidatorRewards(t *testing.T) {
	ctx, engine, bank := testEngine(t, "nint-val-reward")
	pub, priv, err := ed25519.GenerateKey(nil)
	must(t, err)
	engine.Network = "val-reward"
	key := func() string { p, _, _ := ed25519.GenerateKey(nil); return hex.EncodeToString(p) }
	cons := []string{key(), key(), key()}
	n1, n2 := key(), key()
	must(t, engine.Init(ctx, Head{Height: 0, Tip: "genesis"}))
	must(t, engine.initPolicy(ctx, GenesisPolicy{Committee: []string{hex.EncodeToString(pub)}, Threshold: 1,
		OpenValidators: true, ValidatorRewardBps: 500, GenesisValidatorNodes: map[string]string{cons[0]: n1, cons[1]: n2}}))
	var ups []abci.ValidatorUpdate
	for _, c := range cons {
		b, _ := hex.DecodeString(c)
		ups = append(ups, abci.ValidatorUpdate{PubKey: cmtcrypto.PublicKey{Sum: &cmtcrypto.PublicKey_Ed25519{Ed25519: b}}, Power: ValidatorPower})
	}
	engine.initValidators(ctx, ups)
	store := ctx.KVStore(engine.Store)
	sign := func(c string, signed, total int) {
		b, _ := hex.DecodeString(c)
		for i := 0; i < total; i++ {
			countEpochSignature(store, b, i < signed)
		}
	}
	height := 0
	settle := func(credits map[string]int64) {
		t.Helper()
		height++
		var total int64
		for _, c := range credits {
			total += c
		}
		prev := "genesis"
		if height > 1 {
			prev = fmt.Sprintf("e-%d", height-1)
		}
		tip := fmt.Sprintf("e-%d", height)
		chain, err := json.Marshal(map[string]any{
			"epochs": []any{map[string]any{"manifest": map[string]any{"epoch": height, "network": engine.Network,
				"previous": prev, "asset_id": "nint-test-credit-v1", "credit_cap": total}}},
			"result": map[string]any{"chain_tip": tip, "epochs": []any{map[string]any{"epoch": height,
				"history_sha256": tip, "credits": credits}}},
		})
		must(t, err)
		h := sha256.Sum256(chain)
		cp, err := json.Marshal(map[string]any{"height": height, "tip": tip, "network": engine.Network, "export_sha256": hex.EncodeToString(h[:])})
		must(t, err)
		must(t, engine.Apply(ctx, CertifiedExport{Checkpoint: cp, Chain: chain,
			Signature: hex.EncodeToString(ed25519.Sign(priv, append([]byte(domain), cp...)))}))
	}
	bal := func(node string) int64 { return bank.GetBalance(ctx, NodeAccount(node), Denom).Amount.Int64() }
	a := key()

	// V1 firma 10/10 (cobra), V2 8/10 (no llega al 90 %), V3 10/10 pero sin nodo (no cobra).
	sign(cons[0], 10, 10)
	sign(cons[1], 8, 10)
	sign(cons[2], 10, 10)
	settle(map[string]int64{a: 1000})
	if bal(a) != 950 || bal(n1) != 50 || bal(n2) != 0 {
		t.Fatalf("epoch 1: node %d, v1 %d, v2 %d", bal(a), bal(n1), bal(n2))
	}
	if s := bank.GetSupply(ctx, Denom).Amount.Int64(); s != 1000 {
		t.Fatalf("supply %d, want 1000 (no extra NINT)", s)
	}
	// Los contadores vuelven a cero: sin firmas en la época 2, nadie cobra y el nodo recibe todo.
	settle(map[string]int64{a: 1000})
	if bal(a) != 1950 || bal(n1) != 50 {
		t.Fatalf("epoch 2: node %d, v1 %d", bal(a), bal(n1))
	}
	// Dos validadores que cumplen se reparten el 5 % a partes iguales.
	sign(cons[0], 10, 10)
	sign(cons[1], 9, 10)
	settle(map[string]int64{a: 2000})
	if bal(n1) != 100 || bal(n2) != 50 || bal(a) != 3850 {
		t.Fatalf("epoch 3: node %d, v1 %d, v2 %d", bal(a), bal(n1), bal(n2))
	}
	if err := engine.initPolicy(ctx, GenesisPolicy{Committee: []string{hex.EncodeToString(pub)}, Threshold: 1, ValidatorRewardBps: 500}); err == nil {
		t.Fatal("validator reward accepted without open validators")
	}
}

// 19 dic: la parte de validador no paga tesorería (ni invitación); la del trabajo sí.
func TestValidatorShareSinTesoreria(t *testing.T) {
	ctx, engine, bank := testEngine(t, "nint-val-tes")
	pub, priv, err := ed25519.GenerateKey(nil)
	must(t, err)
	engine.Network = "val-tes"
	key := func() string { p, _, _ := ed25519.GenerateKey(nil); return hex.EncodeToString(p) }
	cons := []string{key(), key(), key()}
	tes := NodeAccount(key())
	n1, n2 := key(), key()
	must(t, engine.Init(ctx, Head{Height: 0, Tip: "genesis"}))
	must(t, engine.initPolicy(ctx, GenesisPolicy{Committee: []string{hex.EncodeToString(pub)}, Threshold: 1,
		OpenValidators: true, ValidatorRewardBps: 500, GenesisValidatorNodes: map[string]string{cons[0]: n1, cons[1]: n2},
		TreasuryBps: 700, TreasuryAccount: tes.String()}))
	var ups []abci.ValidatorUpdate
	for _, c := range cons {
		b, _ := hex.DecodeString(c)
		ups = append(ups, abci.ValidatorUpdate{PubKey: cmtcrypto.PublicKey{Sum: &cmtcrypto.PublicKey_Ed25519{Ed25519: b}}, Power: ValidatorPower})
	}
	engine.initValidators(ctx, ups)
	store := ctx.KVStore(engine.Store)
	sign := func(c string, signed, total int) {
		b, _ := hex.DecodeString(c)
		for i := 0; i < total; i++ {
			countEpochSignature(store, b, i < signed)
		}
	}
	height := 0
	settle := func(credits map[string]int64) {
		t.Helper()
		height++
		var total int64
		for _, c := range credits {
			total += c
		}
		prev := "genesis"
		if height > 1 {
			prev = fmt.Sprintf("e-%d", height-1)
		}
		tip := fmt.Sprintf("e-%d", height)
		chain, err := json.Marshal(map[string]any{
			"epochs": []any{map[string]any{"manifest": map[string]any{"epoch": height, "network": engine.Network,
				"previous": prev, "asset_id": "nint-test-credit-v1", "credit_cap": total}}},
			"result": map[string]any{"chain_tip": tip, "epochs": []any{map[string]any{"epoch": height,
				"history_sha256": tip, "credits": credits}}},
		})
		must(t, err)
		h := sha256.Sum256(chain)
		cp, err := json.Marshal(map[string]any{"height": height, "tip": tip, "network": engine.Network, "export_sha256": hex.EncodeToString(h[:])})
		must(t, err)
		must(t, engine.Apply(ctx, CertifiedExport{Checkpoint: cp, Chain: chain,
			Signature: hex.EncodeToString(ed25519.Sign(priv, append([]byte(domain), cp...)))}))
	}
	bal := func(node string) int64 { return bank.GetBalance(ctx, NodeAccount(node), Denom).Amount.Int64() }
	a := key()

	sign(cons[0], 10, 10)
	settle(map[string]int64{a: 1000, n1: 1000})
	// créditos tras el 5 %: a 950, n1 950 + 100 de validador. Tesorería: 7 % de 950 + 7 % de 950 = 132.
	if got := bank.GetBalance(ctx, tes, Denom).Amount.Int64(); got != 132 {
		t.Fatalf("tesorería %d, quiero 132 (sin la parte de validador)", got)
	}
	if bal(n1) != 950-66+100 || bal(a) != 950-66 {
		t.Fatalf("n1 %d, a %d", bal(n1), bal(a))
	}
}
