`timescale 1ns/1ps
// Host-only register model for one CoreGPIO bit. This is an assumption to
// test against the real IP. STUCK reproduces a zero CONFIG readback. It
// makes no claim about what a fixed vendor design drives at the header.
module gpio_model #(parameter WIDTH=16, LINE=0, STUCK=0) (
    input wire PCLK, PRESETN, PSEL, PENABLE, PWRITE,
    input wire [7:0] PADDR,
    input wire [31:0] PWDATA,
    output reg [31:0] PRDATA,
    output wire PREADY, PSLVERR,
    input wire [WIDTH-1:0] GPIO_IN,
    output wire [WIDTH-1:0] GPIO_OUT, GPIO_OE
);
    reg [2:0] config_bits;
    reg latch;
    assign PREADY = 1;
    assign PSLVERR = 0;
    assign GPIO_OUT = WIDTH'(latch) << LINE;
    assign GPIO_OE = WIDTH'(config_bits[2]) << LINE;

    always @(posedge PCLK or negedge PRESETN)
        if (!PRESETN) begin
            config_bits <= 0;
            latch <= 0;
        end else if (PSEL && PENABLE && PWRITE) begin
            if (PADDR == LINE*4 && !STUCK)
                config_bits <= PWDATA[2:0];
            if (PADDR == 8'ha0 && config_bits[0])
                latch <= PWDATA[LINE];
        end

    always @* begin
        PRDATA = 0;
        case (PADDR)
            LINE*4: PRDATA[2:0] = config_bits;
            8'h90: PRDATA[LINE] = config_bits[1] && GPIO_IN[LINE];
            8'ha0: PRDATA[LINE] = latch;
        endcase
    end
endmodule
