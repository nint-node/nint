package settlement

import (
	"crypto/ed25519"
	"encoding/hex"
	"encoding/json"
	"os"
	"testing"

	"cosmossdk.io/log"
	storetypes "cosmossdk.io/store/types"
	"github.com/cosmos/cosmos-sdk/codec"
	"github.com/cosmos/cosmos-sdk/codec/address"
	codectypes "github.com/cosmos/cosmos-sdk/codec/types"
	"github.com/cosmos/cosmos-sdk/runtime"
	"github.com/cosmos/cosmos-sdk/testutil"
	sdk "github.com/cosmos/cosmos-sdk/types"
	authkeeper "github.com/cosmos/cosmos-sdk/x/auth/keeper"
	authtypes "github.com/cosmos/cosmos-sdk/x/auth/types"
	bankkeeper "github.com/cosmos/cosmos-sdk/x/bank/keeper"
	banktypes "github.com/cosmos/cosmos-sdk/x/bank/types"
)

// Veto: una propuesta aprobada se cancela durante los 3 días de espera si la vetan cuentas con al
// menos un tercio del peso fijado al proponer. Antes de VetoFromEpoch, fuera de la espera, sin peso,
// con firma de voto en vez de veto o repetido, el veto no cuenta.
func TestTreasuryVetoDuringTimelock(t *testing.T) {
	keys := storetypes.NewKVStoreKeys(authtypes.StoreKey, banktypes.StoreKey, module)
	ctx := testutil.DefaultContextWithKeys(keys, nil, nil).WithChainID("nint-veto-test")
	registry := codectypes.NewInterfaceRegistry()
	authtypes.RegisterInterfaces(registry)
	cdc := codec.NewProtoCodec(registry)
	authority := authtypes.NewModuleAddress("gov").String()
	auth := authkeeper.NewAccountKeeper(cdc, runtime.NewKVStoreService(keys[authtypes.StoreKey]),
		authtypes.ProtoBaseAccount, map[string][]string{module: {authtypes.Minter, authtypes.Burner}},
		address.NewBech32Codec(Bech32Prefix), Bech32Prefix, authority)
	bank := bankkeeper.NewBaseKeeper(cdc, runtime.NewKVStoreService(keys[banktypes.StoreKey]),
		auth, nil, authority, log.NewNopLogger())
	must(t, bank.SetParams(ctx, banktypes.DefaultParams()))
	store := ctx.KVStore(keys[module])
	var nodes []string
	var privs []ed25519.PrivateKey
	for i := 0; i < 6; i++ {
		seed := make([]byte, 32)
		seed[0], seed[1] = byte(i+1), 7
		priv := ed25519.NewKeyFromSeed(seed)
		nodes = append(nodes, hex.EncodeToString(priv.Public().(ed25519.PublicKey)))
		privs = append(privs, priv)
		if i < 5 { // el nodo 5 no tiene peso
			setU(store, ownDepositKey(NodeAccount(nodes[i])), 100)
		}
	}
	engine := Engine{Bank: bank, Store: keys[module]}
	coins := sdk.NewCoins(sdk.NewInt64Coin(Denom, 1000))
	must(t, bank.MintCoins(ctx, module, coins))
	must(t, bank.SendCoinsFromModuleToAccount(ctx, module, TreasuryAddress(), coins))
	to := sdk.AccAddress([]byte("destino-del-pago"))
	chain := ctx.ChainID()
	propose := func(i int, id string) TreasuryProposal {
		p := TreasuryProposal{ID: id, Node: nodes[i], To: to.String(), Amount: 100, Memo: "pago"}
		p.Sig = hex.EncodeToString(ed25519.Sign(privs[i], treasuryProposalMessage(chain, p)))
		return p
	}
	vote := func(i int, id string) TreasuryVote {
		return TreasuryVote{ID: id, Node: nodes[i], Yes: true, Sig: hex.EncodeToString(ed25519.Sign(privs[i], treasuryVoteMessage(chain, id, true)))}
	}
	veto := func(i int, id string) TreasuryVote {
		return TreasuryVote{ID: id, Node: nodes[i], Veto: true, Sig: hex.EncodeToString(ed25519.Sign(privs[i], treasuryVetoMessage(chain, id)))}
	}
	status := func(id string) string { s, _ := engine.Proposal(ctx, id); return s }

	open := VetoFromEpoch + 10
	approved := open + VotingEpochs
	must(t, engine.applyTreasury(ctx, open, []TreasuryProposal{propose(0, "vetada"), propose(1, "sigue")}, nil))
	must(t, engine.applyTreasury(ctx, open+1, nil, []TreasuryVote{vote(0, "vetada"), vote(1, "vetada"), vote(2, "vetada"),
		vote(3, "vetada"), vote(0, "sigue"), vote(1, "sigue"), vote(2, "sigue"), vote(3, "sigue"),
		veto(4, "vetada")})) // en votación: el veto aún no cuenta
	must(t, engine.applyTreasury(ctx, approved, nil, nil))
	if status("vetada") != "approved" || status("sigue") != "approved" {
		t.Fatalf("approval: %s %s", status("vetada"), status("sigue"))
	}
	p, _ := getProposal(store, "vetada")
	if len(p.Vetoes) != 0 {
		t.Fatal("veto during voting was stored")
	}
	// Firma de voto presentada como veto, nodo sin peso: no cuentan. El 4 veta (20 %): no basta.
	fake := vote(2, "vetada")
	fake.Veto = true
	must(t, engine.applyTreasury(ctx, approved+1, nil, []TreasuryVote{fake, veto(5, "vetada"), veto(4, "vetada"),
		veto(4, "vetada"), veto(4, "sigue")}))
	if status("vetada") != "approved" {
		t.Fatalf("vetoed with 20 %%: %s", status("vetada"))
	}
	p, _ = getProposal(store, "vetada")
	if len(p.Vetoes) != 1 {
		t.Fatalf("vetoes stored: %v", p.Vetoes)
	}
	// El 0 votó sí y ahora veta: 200 de 500 = 40 % >= 1/3 -> cancelada y nunca se paga.
	must(t, engine.applyTreasury(ctx, approved+2, nil, []TreasuryVote{veto(0, "vetada")}))
	if status("vetada") != "vetoed" {
		t.Fatalf("not vetoed at 40 %%: %s", status("vetada"))
	}
	must(t, engine.applyTreasury(ctx, approved+TimelockEpochs, nil, []TreasuryVote{veto(1, "sigue"), veto(2, "sigue")}))
	if status("vetada") != "vetoed" || status("sigue") != "paid" || bank.GetBalance(ctx, to, Denom).Amount.Int64() != 100 {
		t.Fatalf("after timelock: %s %s %d", status("vetada"), status("sigue"), bank.GetBalance(ctx, to, Denom).Amount.Int64())
	}
	// Antes de VetoFromEpoch el veto se ignora (como en los binarios viejos).
	q := proposalState{Status: "approved", Approved: 0, Weights: map[string]uint64{hex.EncodeToString(NodeAccount(nodes[0])): 100}}
	if engine.applyVeto(ctx, VetoFromEpoch-1, &q, veto(0, "x")) || q.Status != "approved" {
		t.Fatal("veto accepted before VetoFromEpoch")
	}
}

// El veto que firma la app en Python (nint_tesoreria.mensaje_veto) lo verifica la cadena.
func TestVetoFromPython(t *testing.T) {
	raw, err := os.ReadFile("testdata/veto_python.json")
	must(t, err)
	var f struct {
		ChainID string       `json:"chain_id"`
		Vote    TreasuryVote `json:"vote"`
	}
	must(t, json.Unmarshal(raw, &f))
	if !f.Vote.Veto || !verifyNodeSig(f.Vote.Node, treasuryVetoMessage(f.ChainID, f.Vote.ID), f.Vote.Sig) {
		t.Fatal("python veto rejected by the chain")
	}
	if verifyNodeSig(f.Vote.Node, treasuryVoteMessage(f.ChainID, f.Vote.ID, false), f.Vote.Sig) {
		t.Fatal("veto signature also valid as a vote")
	}
}

// Tope del 21 %: una cuenta grande no decide sola ni bloquea el quórum.
func TestVoteCap(t *testing.T) {
	w := map[string]uint64{"a": 900, "b": 50, "c": 50}
	c := cappedWeights(w)
	if c["a"] != 210 || c["b"] != 50 || c["c"] != 50 {
		t.Fatalf("capped: %v", c)
	}
	e := Engine{}
	keys := storetypes.NewKVStoreKeys(module)
	ctx := testutil.DefaultContextWithKeys(keys, nil, nil)
	e.Store = keys[module]
	p := proposalState{Weights: w, Votes: map[string]bool{"a": true, "b": false, "c": false}}
	if total, yes, no := e.tallyAt(ctx, p, VoteCapFromEpoch-1); total != 1000 || yes != 900 || no != 100 {
		t.Fatalf("before cap: %d %d %d", total, yes, no)
	}
	// Con el tope: 210 sí contra 100 no de 310 -> participa todo, pero el sí ya no es 90 %.
	if total, yes, no := e.tallyAt(ctx, p, VoteCapFromEpoch); total != 310 || yes != 210 || no != 100 {
		t.Fatalf("with cap: %d %d %d", total, yes, no)
	}
}
