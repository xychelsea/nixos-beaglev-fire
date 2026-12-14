// APB3 register bank. Addresses are byte offsets within this peripheral.
module registers (
    input  logic        pclk,
    input  logic        presetn,
    input  logic        psel,
    input  logic        penable,
    input  logic        pwrite,
    input  logic [31:0] paddr,
    input  logic [31:0] pwdata,
    output logic [31:0] prdata,
    output logic        pready,
    output logic        pslverr
);
    localparam logic [31:0] ID_ADDR      = 32'h00;
    localparam logic [31:0] SCRATCH_ADDR = 32'h04;
    localparam logic [31:0] VERSION_ADDR = 32'h08;

    logic [31:0] scratch;
    wire access = psel && penable && presetn;

    // No wait states. Only the scratch register accepts writes.
    assign pready = 1'b1;
    always_ff @(posedge pclk or negedge presetn) begin
        if (!presetn)
            scratch <= 32'b0;
        else if (access && pwrite && paddr == SCRATCH_ADDR)
            scratch <= pwdata;
    end

    always_comb begin
        prdata = 32'b0;
        pslverr = 1'b0;
        if (access) begin
            case (paddr)
                ID_ADDR: begin
                    prdata = 32'h4256_4631; // ASCII "BVF1"
                    pslverr = pwrite;
                end
                SCRATCH_ADDR: prdata = scratch;
                VERSION_ADDR: begin
                    prdata = 32'h0001_0000; // Major 1, minor 0
                    pslverr = pwrite;
                end
                default: pslverr = 1'b1; // Includes every misaligned address.
            endcase
        end
    end
endmodule
